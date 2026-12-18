# Agent-native 平台：啟動與操作手冊

系統分析與情境見 [platform-system-analysis.md](platform-system-analysis.md)；一頁一頁的操作說明見 [user-guide.md](user-guide.md)，模組完成度見 [platform-architecture.svg](platform-architecture.svg)。本文件只講怎麼跑起來。

## 1. 一次性安裝（Windows，PowerShell）

```powershell
uv venv --python 3.11 .venv
uv pip install --python .venv\Scripts\python.exe -e "engine[dev,mcp]" -e "services/api[dev]" -e services/worker -e "services/platform[dev,mcp,analytics]"
npm --prefix apps/web install
```

* 引擎要求 Python ≥ 3.11（本機系統 Python 是 3.10，所以用 uv 建專案自己的 3.11 venv）。
* 全部是 PyPI／npm 套件；字型（IBM Plex）以 npm 套件打包，內網離線可用。

## 2. 啟動

```powershell
.\scripts\start-platform.ps1
```

等同於兩個程序：

```powershell
.venv\Scripts\python.exe -X utf8 -m uvicorn cellgen_api.main:app --port 8000 --app-dir services/api
npm --prefix apps/web run dev
```

打開 http://localhost:5173 。

> **`-X utf8` 不可省略**：中文 Windows 的預設編碼是 cp950，引擎輸出的 log／結果檔會解碼失敗。
> 平台也會替求解子程序設 `PYTHONUTF8=1`。

### 環境變數（都有預設值）

| 變數 | 預設 | 用途 |
|---|---|---|
| `CELLGEN_PLATFORM_DATA` | `data/platform` | episode 資料庫、wiki、模型、匯出、每次求解的輸出 |
| `CELLGEN_LLM_BASE_URL` | `http://localhost:11434/v1` | Ollama 的 OpenAI 相容端點 |
| `CELLGEN_AGENT_MODEL` | `qwen3:8b` | 地端 agent 用的模型 |
| `CELLGEN_LLM_NUM_CTX` | `16384` | 呼叫 Ollama 的 context 長度（走原生 `/api/chat`） |
| `CELLGEN_LLM_REFLECTOR` | `0` | `1` 時 episode 結束後用 LLM 萃取教訓（會用到 GPU） |
| `CELLGEN_DEFAULT_TIME_LIMIT` | `60` | 每次求解秒數上限 |
| `CELLGEN_PLAYBOOK_THRESHOLD` | `3` | 策略升為「已驗證」需要的有效次數 |
| `CELLGEN_PREDICTOR_MIN_SAMPLES` | `30` | 預測器開始用模型（而非經驗平均）的樣本數 |
| `CELLGEN_EXPLORE_EPSILON` | `0.1` | agent 刻意探索非最佳動作的機率 |
| `CELLGEN_DRC_DECK` | 空 | KLayout DRC deck（`.lydrc`）；未設定時 DRC 檢查回報 `not_configured` |
| `CELLGEN_MAX_PARALLEL_SOLVES` | `2` | 同時求解數 |

## 3. 頁面

| 分頁 | 做什麼 |
|---|---|
| 開發區 | （既有）沙盒＋opencode，和 agent 討論製程、寫積木、smoke、匯出 artifact |
| 實驗區 → 批次實驗 | （既有）artifact × cells |
| 實驗區 → 繞線參數掃描 | 解一次 placement，固定住，用多組參數只重繞線，比 objective／via／線長 |
| 實驗區 → Netlist → Layout | 貼 SPICE／CDL subckt，存檔（可標機密），一鍵生成版面 |
| Agent 工作台 | 開 episode；自己用 action 操作，或交給地端 agent／腳本策略；看版面、步驟、大腦建議、對話；推翻 agent 的步驟 |
| Episodes | 所有軌跡；重播比對；事後標註目標；設為測試集 |
| 知識庫 | 檢索、Playbook（可改寫／升降級）、規則與積木、Wiki（可編輯）、案例、模型缺口；知識體檢（lint） |
| 訓練與評估 | 資料統計、訓練預測器、匯出 SFT／DPO／AGL／Parquet、自動探索、固定測試集評估、背景工作 |

## 4. 讓雲端模型（老師）接進來：MCP

```powershell
claude mcp add cellgen-platform -- D:\STDcellgenerator\.venv\Scripts\python.exe -m cellgen_platform.mcp_server
```

MCP server 透過 HTTP 呼叫 API（API 必須在跑），操作者身分固定為 `cloud_model`；
機密 episode 與機密 netlist 會被 API 拒絕。工具：`list_actions`、`list_cells`、`open_episode`、`act`、`episode_state`、`search_knowledge`。

建議讓老師在開源 preset 上解題：
「用 cellgen-platform 在 FinFET_4T_SH 上把 AOI22_X1 的 objective 壓到最低，每一步說明理由，最後 finish。」

## 5. 把地端模型練成專家

### 5.1 不動權重（今天就有效）
* 每個 episode 結束 → playbook／案例自動更新 → 下一個 agent 的 context 就不同。
* 在「訓練與評估」按「訓練新版本」→ 動作效果預測器上線，agent 每輪都會看到候選動作的預期效果。

### 5.2 SFT／DPO（需要 GPU 機器）
1. 「訓練與評估 → 蒸餾資料集」匯出 SFT JSONL 與 DPO JSONL（OpenAI messages＋tools 格式）。
2. 在 GPU 機器上（例：Unsloth 單卡）：
   ```python
   from datasets import load_dataset
   from trl import SFTConfig, SFTTrainer, DPOConfig, DPOTrainer
   # SFT：每行有 messages 與 tools（對話式、含 tool_calls），SFTTrainer 會套 chat template
   sft = load_dataset("json", data_files="sft-XXXX.jsonl", split="train")
   SFTTrainer(model="Qwen/Qwen3-8B", train_dataset=sft, args=SFTConfig(output_dir="qwen3-cellgen-sft")).train()
   # DPO：每行有 prompt / chosen / rejected（皆為 messages 清單）
   dpo = load_dataset("json", data_files="dpo-XXXX.jsonl", split="train")
   DPOTrainer(model="qwen3-cellgen-sft", train_dataset=dpo, args=DPOConfig(output_dir="qwen3-cellgen-dpo")).train()
   ```
   單卡可改用 Unsloth 載入 4-bit 模型再交給同樣的 Trainer；確切參數依你安裝的 TRL 版本調整。
3. 轉 GGUF 後 `ollama create qwen3-cellgen -f Modelfile`，設定 `CELLGEN_AGENT_MODEL=qwen3-cellgen`。
4. 「固定測試集評估」跑 `llm_both`，與前一版比較；有進步才上線。

### 5.3 RL：Agent Lightning（Linux／WSL2＋GPU）
* Agent Lightning v1.0 的 local runner 不支援原生 Windows，GRPO 需要 verl＋vLLM。
* rollout 入口：`cellgen_platform.rl.agl_agent:CellGenAgent`（模型呼叫自動改走 `AGL_OPENAI_BASE_URL`，
  reward 由驗證器決定：未通過 −1；通過 0.1～1.0 依改善幅度）。
* 任務集：「匯出 → Agent Lightning 任務」（JSON lines，每行一個任務）。
* Trainer 設定重點（Hydra，鍵名取自 AGL 文件）：
  ```yaml
  agentlightning:
    agl_base_url: http://localhost:8080
    local:
      agent_class: cellgen_platform.rl.agl_agent.CellGenAgent
      env_map: {TASK: input}
    rollout_timeout_seconds: 1800
    trace_aggregator: {level: trajectory}
  actor_rollout_ref:
    model: {path: Qwen/Qwen3-8B}
  ```
  rollout 機器要設 `CELLGEN_API_URL` 指向本平台。reward 事件的格式（`report_reward`）請對照部署的 AGL 版本確認，這是唯一可能要改的地方。

## 6. 測試

```powershell
.venv\Scripts\python.exe -X utf8 -m pytest -q services/platform/tests -p no:asyncio
```

`test_platform.py` 用假的求解器（毫秒級），`test_engine_e2e.py` 跑真引擎解 INV_X1。

## 7. 已知限制

* 引擎在同一設定下不保證版面相同，只保證指標（`docs/solve-reproducibility.md`）；重播比對的是 status 與 objective。
* `resolve_window` 只在 placement 層級放開視窗；繞線每次整體重算。
* 引擎目前沒有輸出 GDS，DRC 要先接 GDS 輸出並提供 deck；目前驗證器做 CP-SAT 狀態＋結構檢查（開路、短路、越界、層數）。
* 既有 worker 的取消測試在 Windows 失敗（用到 POSIX process group），平台自己的求解改用 `taskkill /T`。

## 8. 積木代數（開發區 → 積木代數）

* 編輯器裡寫 spec（schema `smtcell/constraint-algebra@1`），右下即時顯示驗證結果、canonical form，以及是否和現有積木同義。
* 「存進積木庫」會寫到 `data/platform/blocks/algebra/<id>.json`。左邊點選的 built-in 會被記為「取代對象」。
* 「開始證明」會對每個 cell 解三次：預設、關掉規則、換成積木。結果顯示在覆蓋率地圖和積木庫上。
* agent 用 `compose_block` 動作組新積木，規則和人一樣：不合法就拒絕，缺 primitive 就記進補積木佇列。
* 開發區的「沙盒」需要 `opencode` CLI（`npm i -g opencode-ai`，或設 `CELLGEN_OPENCODE_BIN`）。沒裝時 API 會回 503，說明缺什麼。
