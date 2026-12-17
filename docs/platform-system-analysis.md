# Agent-native P&R 平台：系統分析、模組安排與使用情境

日期：2026-12-18　　分支：`claude/agent-native-platform`
依據：《Agent-native P&R 平台設計規格》（使用者提供）＋本 repo 現況（CellGenerator Studio）。

本文件回答三件事：

1. 現有系統（開發區＋實驗區）要怎麼長成「四個支柱」的平台。
2. 每個模組用什麼現成的開源元件、哪些必須自建、為什麼。
3. 平台上會發生哪些使用情境（scenarios），每個情境經過哪些模組、留下什麼資料。

---

## 1. 現況盤點（不重寫的部分）

| 既有元件 | 位置 | 在新平台中的角色 |
|---|---|---|
| CP-SAT 引擎（SMTCellUCSD 2.0） | `engine/` | **CP-SAT 核心**。同步 place & route，單一 CLI：`python -m src.cellgen.run` |
| Constraint plugin 層（`@constraint`、5 個掛點、59 條 builtin 可停用） | `engine/src/cellgen/plugins/` | **積木**。開發區產生新積木，實驗區組合積木 |
| 開發區（沙盒＋opencode） | `services/api`＋`apps/web` | 人與 agent 討論新製程架構、在沙盒寫積木、smoke 驗證、匯出 artifact |
| 實驗區（批次 run） | `services/api/experiments.py`＋`services/worker` | 對一批 cell 跑 artifact，比 objective／walltime |
| 製程架構 IR、routing-grid IR、stack3d | `tools/` | 製程描述（另一個 session 正在做積木覆蓋率實驗，本分支不動） |

### 引擎已經提供、可以直接對應到 Action 的旋鈕

實測引擎的 cell config（`engine/src/cellgen/archit/config.py`）後發現，規格書草案中的大多數 action 都**已經有對應的 CP-SAT 參數**，不必改引擎：

| 規格書 action | 引擎旋鈕 | 備註 |
|---|---|---|
| `solve_full` | `max_time`、`seed`、`model_preset` | 一律帶時間上限＋固定 seed |
| `set_objective_weights` | `metal_cost`、`via_cost`、`virtual_edge_cost`、`use_objective_set` | |
| `enable_dummy_slots` | `insert_num_db`（diffusion break 數量上限） | dummy ＝ diffusion break |
| `enable_mirror`／`set_hint`／`fix_instances` | `inject_placement = [(tran, x, y, flip)]` | flip 就是 mirror；x 用 `.res` 的物理座標 |
| `resolve_window`（LNS） | 視窗外的電晶體用 `inject_placement` 固定，視窗內放開 | placement 層級的 LNS，第一版即可用 |
| `relax_rule`／`add_constraint` | 停用 builtin、掛 plugin（積木） | 積木 ＝ plugin |
| 「拿 placement 去跑繞線實驗」 | `enable_routing=false` 先解 placement，再把結果 inject 回去、換參數只解繞線 | 實驗區新功能 |
| `rip_up_nets` | `inject_arc`／`inject_edge` 保留其他 net 的繞線 | 第一版：固定 placement 後整體重繞 |

### 兩個必須正視的事實

1. **版面幾何不可重現**（`docs/solve-reproducibility.md`）：同設定連跑四次，objective 相同但版面有三種。
   → **重播的定義改為「指標可重現」**：重播 episode 時，逐步比對 status／objective，不比幾何。
   每一步的完整結果（`.res`）仍存在結果層，所以「當時的版面」永遠查得到，不需要靠重算。
2. **CP-SAT 每次都是重建模型**（subprocess per solve），沒有常駐的 model 物件。
   → Agent 操作的「CP-SAT 模型」在平台中表示為一份**模型設定（ModelConfig）**：preset、cell、overrides、
   積木組合、注入的 placement。每個 action 是對 ModelConfig 的一個純函式轉換＋（必要時）一次求解。
   所以「狀態由事件重建」是自然成立的：把 action 依序套在初始 ModelConfig 上，就得到任何一步的設定。

---

## 2. 系統架構

```
                 ┌──────────── 操作者 ────────────┐
   人（Web UI）   雲端強模型（MCP，老師）   地端 agent（Ollama qwen3:8b，學生）   自動探索
        │               │                         │                          │
        └───────────────┴──────────┬──────────────┴──────────────────────────┘
                                   ▼
                 Action API（唯一入口；Pydantic 定義、版本號、操作者身分）
                    │                 │                    │
                    ▼                 ▼                    ▼
          ModelConfig 轉換       CP-SAT 核心（engine）    獨立驗證器
          （純函式、可重播）     subprocess、時限、seed    status／結構檢查／KLayout DRC（有 deck 時）
                    │                 │                    │
                    └────────┬────────┴────────────────────┘
                             ▼
              Episode 資料庫（SQLite，append-only 事件）
        原始層 │ 事件層 │ 結果層 │ 特徵層（DuckDB/Parquet 匯出）│ 對話層
                             │
             ┌───────────────┼──────────────────────┐
             ▼               ▼                      ▼
       顯式大腦            隱式大腦                 RL 迴圈
   wiki＋playbook＋案例    動作效果預測器            Context 層（ACE 增量更新）
   規則（DRC 法律）        SFT／DPO 資料集          推薦層（預測器＋ε 探索）
   SQLite FTS5 檢索        Agent Lightning 介接     權重層（Agent Lightning，Linux＋GPU）
             │               │                      │
             └───────────────┴──────────┬───────────┘
                                        ▼
                              回饋給地端 agent 的 context 與權重
```

平台程式碼集中在新套件 **`services/platform/cellgen_platform/`**，以 FastAPI router 掛進既有的 API，
不改動開發區、實驗區既有的行為。前端在 `apps/web` 新增分頁。

---

## 3. 模組清單與選型

原則：**能用現成的就不自建**；自建的只有規格書明說沒有現成工具的部分（EDA 狀態特徵化、action 定義）與膠水層。

| # | 模組 | 職責 | 選用元件 | 自建部分 | 階段 |
|---|---|---|---|---|---|
| M1 | **Action Registry** | 每個 action 的名稱、Pydantic 參數、版本、唯讀與否、對 ModelConfig 的轉換 | Pydantic v2（JSON Schema 直接當 tool schema） | action 定義本身 | 1 |
| M2 | **Action Service** | 唯一入口：驗證參數 → 寫事件 → 執行 → 寫結果 → 算 Δ | FastAPI | 執行流程 | 1 |
| M3 | **Solver Runner** | 在背景執行緒跑引擎，時限＋seed，可取消 | 既有 `cellgen_worker.executor.RunExecutor`（直接重用） | Windows 安全的取消 | 1 |
| M4 | **結果解析器** | `.res` → placement、routing segment、via 數、各層線長 | — | 自建（引擎專屬格式） | 1 |
| M5 | **獨立驗證器** | 結構化判定 episode 成敗 | KLayout（`klayout` 已是引擎依賴）＋DRC deck；Netgen（LVS，之後） | 驗證器介面＋內建結構檢查（短路、開路、越界） | 1 |
| M6 | **Episode 資料庫** | 五層資料、append-only、由事件重建狀態、重播 | SQLite（標準庫，WAL 模式）；分析用 DuckDB 讀 Parquet 匯出 | schema 與重播器 | 1 |
| M7 | **MCP Server** | 把 Action API 包成 MCP tools，給 Claude Code／opencode／雲端模型 | 官方 `mcp` Python SDK（FastMCP） | tool 轉接 | 1 |
| M8 | **地端 Agent** | 讀顯式大腦＋預測器提示 → 呼叫 action → 迭代 | Ollama 的 OpenAI 相容端點（`/v1/chat/completions`）＋ `qwen3:8b` | agent loop、context 組裝 | 1 |
| M9 | **LLM 追蹤** | 對話與 tool call 追蹤、匯出微調 | 對話層存成 OpenAI messages 格式；可選接 Langfuse（OTel） | — | 1 |
| M10 | **顯式大腦：規則庫（法律）** | DRC 與 constraint 規則：每條 builtin／plugin 一頁，可查詢 | 由引擎 builtin registry 自動產生 | 產生器 | 2（本次先做） |
| M11 | **顯式大腦：Playbook** | ACE 風格條目：條件 → 建議 → 有效／有害次數 → 證據 episode | ACE（ace-agent/ace）的 Generator／Reflector／Curator 機制；delta 更新、禁止整份重寫 | 本地實作（ACE 的程式碼綁特定 benchmark，借機制不借程式） | 2（本次先做） |
| M12 | **顯式大腦：Wiki** | patterns／actions／cases 的 markdown 頁，人可編輯 | Karpathy LLM Wiki 目錄慣例；markdown 檔 | ingest／lint | 2（本次先做） |
| M13 | **檢索** | 任何時候都能 retrieve 規則、playbook、wiki、案例 | SQLite FTS5（全文，零安裝）＋ numpy 餘弦相似度（案例特徵）；之後可換 pgvector | 索引器 | 2（本次先做） |
| M14 | **反思／整理** | episode 結束後萃取教訓、增量更新計數 | 規則式 reflector（預設，不佔 GPU）＋可選 LLM reflector（Ollama） | 自建 | 2 |
| M15 | **狀態特徵化** | 給 LLM 的文字摘要＋給模型的數值向量（電晶體數、net 數、各層線長、via、擁擠度格） | numpy | 自建（規格書指明無現成） | 1 |
| M16 | **隱式大腦 #1：動作效果預測器** | (特徵, action, 參數) → 預測 Δobjective、成功機率 | scikit-learn（`HistGradientBoosting`，已是引擎依賴） | 訓練與推論包裝 | 3（本次先做骨架） |
| M17 | **隱式大腦 #3：蒸餾資料集** | 成功軌跡 → SFT JSONL；成功／失敗對 → DPO JSONL | 格式對齊 TRL／LLaMA-Factory／Unsloth | 匯出器 | 3（本次先做匯出） |
| M18 | **RL：Agent Lightning 介接** | 把地端 agent 變成 AGL rollout；reward ＝ 驗證器結果 | Microsoft Agent Lightning v1.0（Trainer＝verl＋vLLM，需 Linux＋GPU；API Gateway 代理模型呼叫並收集 token） | adapter：agent 讀 `AGL_OPENAI_BASE_URL`，任務集匯出 | 4（本次先做 adapter） |
| M19 | **自動探索** | 擾動 cell／參數製造難題，用閒置算力系統性嘗試 action 組合 | — | 任務產生器＋排程 | 2 |
| M20 | **評估** | 固定測試集；比較 純 agent ／＋顯式 ／＋兩個大腦 | — | 評估腳本 | 2 |
| M21 | **前端** | 開發區、實驗區、Agent 工作台、Episode 重播、知識庫、訓練 | 既有 Vite＋React＋Tailwind＋TanStack Query；設計準則取自 Anthropic `frontend-design` skill | 頁面 | 1 |

### 為什麼不選某些東西

* **不用 Celery 跑 agent 的求解**：實驗區既有的 Celery 路徑需要 Redis，本機沒有。平台的 action 是互動式、一次一步，
  用 API 程序內的執行緒池直接呼叫 `RunExecutor` 即可；批次實驗仍走既有 Celery 路徑。
* **不在本機跑 Agent Lightning Trainer**：AGL v1.0 的 local runner 不支援原生 Windows，且 GRPO 更新需要 verl＋vLLM。
  本次只做 adapter 與任務集匯出，訓練在 WSL2／Linux GPU 機器上跑（見 §6）。
* **不直接微調大模型**：學生模型選 `qwen3:8b`（已在你的 Ollama），之後 SFT 用 Qwen3-8B 的 HF 權重＋Unsloth（單卡）。
* **Langfuse 選用而非必要**：對話層本身已存成 OpenAI messages＋tool_calls 格式，可以直接拿去 SFT；
  要做跨 session 的 trace 檢視時再起 Langfuse（需要 Docker／Postgres）。

---

## 4. 資料模型（Episode 資料庫）

| 表 | 層 | 主要欄位 |
|---|---|---|
| `episodes` | 原始層 | `id`、`task`（初始請求）、`goal`、`hindsight_goal`、`operator`、`initial_config`（ModelConfig JSON）、`versions`（engine git、action 版本、constraint 模型、agent／prompt 版本）、`status`（open／success／abandoned／taken_over）、`split`（train／test） |
| `events` | 事件層 | `episode_id`、`seq`、`ts`、`operator`、`kind`（action／message／verdict／override／note）、`action`、`action_version`、`params`、`config_after`（套用後的 ModelConfig） |
| `results` | 結果層 | `event_id`、`status`、`objective`、`walltime`、`metrics`（via 數、各層線長…）、`delta`（相對上一個可行解）、`verifier`（JSON）、`artifacts`（res／png 路徑） |
| `features` | 特徵層 | `event_id`、`vector`、`summary`（給 LLM 的文字）；可隨時由前三層重算 |
| `messages` | 對話層 | `episode_id`、`seq`、`role`、`content`、`tool_calls`、`tool_call_id`、`model` |

重播：取 episode 的 `initial_config` 與 action 事件序列，逐一重新套用與求解，比對每一步的 status 與 objective。

---

## 5. Action 清單（v1）

| Action | 唯讀 | 對 ModelConfig 的影響 | 是否求解 |
|---|---|---|---|
| `load_cell` | | 選 preset／cell（或上傳的 SPICE／CDL netlist） | 否 |
| `solve_full` | | 時限、seed | 是 |
| `solve_placement_only` | | `enable_routing=false` | 是 |
| `route_with_placement` | | 把目前解的 placement 全部 inject，換繞線參數 | 是 |
| `resolve_window` | | 視窗外 inject 固定，視窗內放開（LNS） | 是 |
| `set_hint`／`fix_instances`／`unfix_instances` | | 編輯 `inject_placement` | 否 |
| `enable_mirror` | | 指定電晶體的 flip | 否 |
| `enable_dummy_slots` | | `insert_num_db` | 否 |
| `set_objective_weights` | | `metal_cost`、`via_cost`、`virtual_edge_cost` | 否 |
| `set_solver_option` | | 白名單內的 speedup／routing 旗標 | 否 |
| `relax_rule`／`restore_rule` | | 停用／恢復 builtin constraint | 否 |
| `add_block`／`remove_block` | | 掛上／拿掉積木（plugin artifact） | 否 |
| `query_state` | ✓ | — | 否 |
| `query_knowledge` | ✓ | — | 否 |
| `run_verifier` | ✓ | — | 否 |
| `finish` | | 結束 episode，標記結果與 hindsight 目標 | 否 |

設定類 action 不求解，讓 agent 能一次調好幾個旋鈕再解一次——求解是唯一昂貴的步驟。

---

## 6. 四個支柱怎麼落地

### 支柱一：資料收集器
所有入口（Web UI 按鈕、MCP tool、地端 agent、自動探索）最後都呼叫 `ActionService.execute(episode, action, params, operator)`。
**不存在繞過它的路徑**：前端的平台頁面只打 `/api/platform/*`。人推翻 agent（`override` 事件）、失敗、放棄都照存。

### 支柱二：顯式大腦
* **規則（法律）**：引擎 59 條 builtin＋所有積木，各自一頁：做什麼、在哪個掛點、加了幾條 CP-SAT constraint、哪些 episode 停用過它、停用後的結果。
* **Playbook**：`[pb-0042] 條件 → 建議 action ／ 有效 n 次、有害 m 次 ／ 適用版本 ／ 證據 episode`。
  Reflector 在 episode 結束後比對每個 action 的 Δ，Curator 只做 `ADD` 或 `COUNT` 兩種 delta 操作；
  有效次數未達門檻（預設 3）時狀態是 `candidate`，不會進入 agent 的 context。
* **案例庫**：每個 episode 的最終特徵向量＋做了什麼＋效果；以餘弦相似度檢索。
* **檢索**：`query_knowledge(text, cell?)` 同時查 FTS5（規則、playbook、wiki）與案例相似度，任何時候都能叫。
* **Lint**：回到 episode 資料庫重算每條 playbook 的計數，對不上就標 `stale`；engine 版本變更時標「待驗證」。

### 支柱三：隱式大腦
* **動作效果預測器**：每次 action 都產生一筆 (特徵, action, 參數) → Δ 樣本；資料量足夠（預設 ≥ 30 筆）就能訓練，
  agent 的 context 會出現「預測 `route_with_placement` 降低 objective 約 X」這類提示。
* **蒸餾資料**：`/api/platform/datasets/sft`、`/dpo` 匯出 JSONL，格式直接給 TRL／LLaMA-Factory 用。
  老師軌跡（`operator=cloud_model` 或 `human`）且驗證器通過 → SFT；同一任務的成功／失敗對 → DPO。

### 支柱四：RL 迴圈
| 層次 | 本次交付 |
|---|---|
| Context 層 | ✅ playbook 隨每個 episode 增量更新，下一次 agent 的 context 就變了 |
| 推薦層 | ✅ 預測器排序候選 action；agent 設定 ε（預設 0.1）偶爾採非最佳建議 |
| 權重層 | ✅ adapter：`cellgen_platform.rl.agl_agent` 讀 `AGL_OPENAI_BASE_URL` 把模型呼叫導向 AGL Gateway，episode 結束以驗證器 reward 回報；`/datasets/agl-tasks` 匯出任務集（JSON list）。訓練本身要在 Linux＋GPU 上跑 |

**終極目標「專家自己調 placement 讓繞線乾淨好繞」** 在 action 空間中的意思是：
agent 學會在 `solve_placement_only` 之後，用 `fix_instances`／`enable_mirror`／`resolve_window` 改 placement，
再 `route_with_placement`，使 objective（線長＋via）下降、驗證器通過。這條路徑的每一步都已經是可記錄、可學習的 action。

---

## 7. 使用情境（Scenarios）

每個情境寫明：誰、做什麼、經過哪些模組、留下什麼資料。

### A. 開發區

**S1　討論新製程架構並補積木**
工程師在開發區與 agent（opencode）討論新製程（例如 CFET 的 MIV 規則）。Agent 在沙盒裡寫一個 `@constraint` 積木，跑 smoke。
→ 開發區（既有）→ 匯出 artifact → 積木登錄到顯式大腦的規則庫（新頁面，標記「由開發區產生」）。
**留下**：artifact、規則頁。

**S2　組合既有積木**
新製程的規則能由既有 builtin＋積木組出來：在平台建立 episode，`relax_rule` 停掉不適用的 builtin、`add_block` 掛上積木，`solve_full` 驗證。
→ Action API → CP-SAT → 驗證器。**留下**：episode（積木組合 → 可行性），之後 reflector 會寫出「此組合在哪些 cell 可行」。

**S3　組不出來就補積木**
S2 的 episode 不可行或驗證器抓到違規 → 平台在 episode 上標記「模型缺口」（verifier 抓到但 CP-SAT 沒擋住）。
工程師帶著這個缺口回到 S1 補積木。**留下**：缺口清單（規格書的「差異回饋」）。

### B. 實驗區

**S4　批次跑 artifact（既有）**
挑 artifact＋一批 cell，各自求解，比 objective／walltime。

**S5　拿 placement 跑各種繞線參數**
從某個 episode 或 run 的解取出 placement，固定住，掃 `via_cost`／`metal_cost`／`limit_m2_usage` 等參數只重繞。
→ `solve_placement_only` → 多個 `route_with_placement`。**留下**：每組參數一筆結果，成為預測器的樣本。

**S6　SPICE netlist → layout**
上傳一份 SPICE／CDL subckt，平台存成 netlist 檔，`load_cell` 指向它，`solve_full` 產生版面。
→ **留下**：原始層記錄 netlist 的 hash（客戶設計只存 hash＋特徵）。

### C. Agent 工作台（地端模型）

**S7　地端 agent 解一顆 cell**
使用者在工作台輸入「把 AOI21_X1 的線長再壓低」。Agent（qwen3:8b）先 `query_knowledge`、`query_state`，
依 playbook 與預測器提示選 action，迭代直到改善或達步數上限，最後 `finish`。
→ 每個 tool call 都是 Action API 事件；推理與對話進對話層。

**S8　人推翻 agent**
使用者看到 agent 建議 `enable_dummy_slots`，判斷不對，改成 `enable_mirror`。平台記一筆 `override` 事件。
→ 這是最有價值的專家資料：DPO 的（被拒、被選）對。

**S9　人接手**
Agent 卡住，使用者在同一個 episode 繼續手動操作（UI 按鈕同樣是 action），episode 結果標為 `taken_over`。

### D. 雲端老師

**S10　Claude Code 透過 MCP 解題（老師軌跡）**
在 Claude Code 設定平台的 MCP server，讓雲端模型在**開源／合成**設計上解題，`operator=cloud_model`。
→ 驗證器通過的軌跡進 SFT 資料集。平台在 MCP 層拒絕對標為 `confidential` 的設計開 episode。

### E. 自我強化

**S11　自動探索（冷啟動）**
閒置時，探索器對既有 cell 做擾動（縮時限、`insert_num_db=0`、停用 speedup、改成本權重），隨機或依預測器挑 action 組合，
`operator=auto_explore`。**留下**：大量 (state, action, Δ) 樣本與失敗例。

**S12　Ingest：episode 結束 → 知識更新**
每個 episode 結束自動跑 reflector／curator：更新 playbook 計數、新增案例、規則頁的統計。下一個 agent 立刻看得到。

**S13　Lint：知識體檢**
定期（或按鈕）重算 playbook 計數、找矛盾條目、標出因 engine 版本變更而待驗證的條目。

**S14　隨時檢索知識**
人在知識庫頁、agent 用 `query_knowledge`、Claude Code 用 MCP：查「M2 擁擠時 mirror 有沒有用」→ 回傳規則、playbook、相似案例。

**S15　訓練預測器**
樣本數過門檻後，按下「訓練」產生新版預測器（帶版本號），agent 的 context 自動改用新版本。

**S16　匯出蒸餾資料並微調學生模型**
匯出 SFT／DPO JSONL → 在 GPU 機器上用 Unsloth／TRL 微調 Qwen3-8B → 匯成 GGUF → `ollama create` 新模型 → 平台設定切換模型名。

**S17　Agent Lightning RL**
匯出任務集 → Linux 機器上 `agl-server`＋`agl-controller`＋trainer，rollout 跑的就是平台的地端 agent（模型呼叫走 AGL Gateway）；
reward ＝ 驗證器結果＋Δobjective。

**S18　固定測試集評估**
把一組 episode 任務標為 `test`（不進訓練資料），定期跑「純 agent／＋顯式大腦／＋兩個大腦」三種設定，比通過率、平均步數、每步改善量。

**S19　重播與稽核**
任選一個 episode 重播：逐步比 status／objective，確認資料庫可以重現結果；版本不同時顯示差異。

---

## 8. 部署與限制

* 全部元件：Python 3.11＋（引擎要求）、Node 24；SQLite／DuckDB 為檔案型，零服務安裝。
* Ollama：`http://localhost:11434`，模型 `qwen3:8b`（設定 `CELLGEN_AGENT_MODEL` 可換）。
* 客戶設計：episode 可標 `confidential`；MCP（雲端）入口拒絕操作；資料集匯出預設排除。
* 已知限制：
  * placement 注入是 transistor 層級，`resolve_window` 只放開 placement；繞線一律在求解時整體重算。
  * 驗證器目前做 CP-SAT 狀態＋結構檢查（開路、越界、層數）；**KLayout DRC 需要一份製程 DRC deck**（設定 `CELLGEN_DRC_DECK`），
    沒有 deck 時驗證器明確回報 `drc: not_configured`，不會假裝通過。
  * 引擎目前沒輸出 GDS（`gds/` 為空），DRC 要先接 GDS 輸出。

---

## 9. 積木代數併入平台（2026-12-18，由本分支接手整體設計）

積木分支（`claude/process-architecture-code-wv4kgt`，`bb51de6`）已合進本分支。那邊的分析
（[`docs/agent-native/01-system-analysis.md`](agent-native/01-system-analysis.md)）和本文件的結論一致：
兩區共用一個 Action API；重播只比指標；顯式大腦是開發區的沉澱，實驗區是資料來源。以下是接手後定下的設計。

### 9.1 代數積木是平台的「一般積木」，不另開一條路

| 層 | 做法 |
|---|---|
| 引擎 | `engine/src/cellgen/algebra/`：spec（JSON）→ 靜態驗證 → canonical form → 編譯成 CP-SAT。以一般 plugin 身分註冊。 |
| 平台積木庫 | `cellgen_platform/algebra.py`：讀引擎 `specs/` 和 `data/platform/blocks/algebra/`。掛載時產生三行 plugin 檔（`register(Spec.from_json(...))`），走與 Python 積木完全相同的 `--plugin-dir` + manifest。 |
| Action | 新增 `compose_block {spec, replaces?, params}`：靜態驗證 → 同義偵測（canonical form 相同就掛現成的）→ 存檔（記作者、episode、取代哪條 built-in）→ 掛載，有 `replaces` 時同步關掉那條 built-in。 |

**為什麼：** agent 只能「組合」，不能寫 Python，於是 agent 能產生的規則空間是有限、可驗證的（action masking 的前提）。
不合法的 spec 在求解前就被拒，而且被拒本身也記成 `rejected` 事件，這是負樣本。

### 9.2 「補積木」是一個有數字的佇列

組不出來時（用到未實作的 primitive），拒絕的同時記一筆 `primitive_requests`。
「補積木佇列」把兩個訊號放在一起：

* **紙上需求**：覆蓋率實驗量到這個 primitive 擋住幾條 built-in；
* **實際需求**：agent 和人實際要求過幾次。

決定下一個 primitive 先做誰，看這張表，不憑感覺。

### 9.3 證明是平台工作，不只是單元測試

`POST /algebra/prove`：對每個 cell 解三次，分別是預設、關掉 built-in（對照）、換成積木。

| 結論 | 條件 |
|---|---|
| 已證明等價 | 每個 cell 的換成積木 = 預設 |
| 測不出差異 | 換成積木 = 預設，但對照組也 = 預設。這批 cell 分不出有沒有這條規則，要換更難的 cell |
| 結果不同 | 有任一 cell 的換成積木 ≠ 預設 |

結果寫進 `block_proofs`，並在「覆蓋率地圖」上和紙上分類並排。
`prohibit_left_boundary` 已在平台上實測：INV_X1 對照組 1020 ≠ 1021，四個 cell 全等，判為等價。

> 限制：objective 相等是必要條件，不是逐條邊相同。逐邊比對要在引擎內做（`engine/tests/test_algebra.py::TestSelectorFidelity`）。
> 平台證明的定位是「大量、便宜、跨 cell」，引擎測試是「少量、嚴格」。

### 9.4 介面：開發區分兩個子頁

* **沙盒**：原本的 opencode 工作區，和 agent 討論、寫 Python 積木。
* **積木代數**：左邊是覆蓋率地圖（50 條 built-in 依分類，附證明狀態）；中間是 spec 編輯器（毫秒級驗證、canonical form、同義偵測）和等價證明；右邊是代數積木庫和補積木佇列。

代數的 README 和覆蓋率報告同步成 wiki 頁（`algebra/README`、`algebra/coverage`），agent 用 `query_knowledge` 就查得到怎麼組合。

### 9.5 接下來的順序（回答積木分支的問題）

積木分支問的是「先補 primitive，還是先把其餘 19 條證完」。決定：**先證**，理由有三：

1. 「20 條可組合」現在還是讀 code 的判斷。先證才知道 primitive 清單本身對不對：證的過程可能像 `along/touch` 一樣冒出新 selector 參數，那比新 primitive 更基礎。
2. 證明現在是平台上的一鍵工作，邊際成本低；而且每次證明都會產生 episode 等級的資料。
3. 證完的 20 條就是 agent 第一批能「拿來改」的範本。`compose_block` 的價值取決於庫裡有多少可信的積木。

執行方式：
* 每條寫成 `engine/src/cellgen/algebra/specs/<id>.json`。
* 先在平台上用 `INV_X1, NAND2_X1, NOR2_X1, AOI21_X1, NAND3_X1` 證。判為「測不出差異」的再加 CFET／QFET preset 或更大的 cell。
* 證過的補一條引擎內的逐邊測試。

之後依補積木佇列的 roadmap 做 `iff`（已有）→ `segment_end` → `run_length`，到 89%。

---

## 10. 評分不能被旋鈕改寫（2026-12-18，第一次真跑地端模型後）

第一次讓 qwen3:8b 真的操作時，抓到三個問題。三個都會讓「RL 在進步」變成假象：

| 問題 | 後果 | 修法 |
|---|---|---|
| FinFET／CFET 寫死邊成本，`via_cost` 等設定只有 QFET 讀 | 所有 `set_objective_weights` 在 FinFET 上都沒有作用；一整夜的 playbook 都在學「改權重沒用」 | 引擎三個架構都讀設定；預設 `null` 表示「架構原本的成本」，所以所有既有結果不變（NAND2 3040、CFET INV 1034、QFET INV 999）。CFET 的 HPWL 下界也跟著讀同一個值，否則降低 via 成本會錯切掉解 |
| 修好之後，旋鈕能改寫自己的分數 | `via_cost=0` 就能讓 objective「變好」，版面完全一樣 | 平台的評分改用 **score**：同一份版面，用架構的參考邊成本重新計價（從 `.var` 讀出實際用到的邊）。實測 via 成本 5／1／6 時 solver 給 3040／3012／3047，是同一個繞線，score 都是 3040。CFET 改了 via 成本時無法精確分辨長 via，score 記為 None，不亂猜 |
| `relax_rule` 能用違規版面換分數 | 結構驗證器看不出違規 | 驗證器新增 `rules_intact`：關掉的 built-in 如果沒有被「已證明等價」的積木取代，這次結果就不算通過 |

另外兩個評估上的漏洞也一起補了：
* 測試集 episode（`split=test`）原本會寫進 playbook 和案例庫，等於讓 agent 先看到考題。現在 ingest 和 lint 都會跳過它們。
* 「不用大腦」的對照組（llm_pure）原本仍然能呼叫 `query_knowledge`／`predict_effects`。現在關掉的大腦，連工具也一併拿掉。

**原則：** agent 能改的東西（權重、規則、積木）都是「搜尋的方式」，不能是「評分的標準」。評分只看參考成本下的 score、完整規則，加上獨立驗證。

## 11. 兩段式（先擺後繞）與 context 長度（2026-12-18）

**num_ctx。** Ollama 預設用 4096 token 的 context 跑 qwen3:8b，但第一輪 prompt（system prompt + 工具表）就有約 2.7k token，再加一兩次工具回傳就會超過。超過的部分 Ollama 不報錯，直接從最舊的開始丟掉，也就是 system prompt 最先不見。OpenAI 相容的 `/v1` 端點設定不了 num_ctx，所以本機 Ollama 改走原生 `/api/chat` 並帶 `options.num_ctx`（`CELLGEN_LLM_NUM_CTX`，預設 16384，約 6 GB VRAM）。接 AGL gateway 或其他伺服器時仍走 `/v1`。prompt 超過窗口 90% 時會留 warning。在這之前跑的 llm_pure eval 已標成 aborted。

**placement-only 原本沒有作用。** `enable_routing=false` 只有 QFET 有讀，FinFET／CFET 一樣把整套繞線模型建出來。結果 DFFHQN_X1 的 `solve_placement_only` 有 40 萬條限制式，60 秒內找不到解。修好後是 3.2 萬條，8 秒 OPTIMAL。

**placement-only 也要合法。** 跳過 routing 階段時，同時跳過了一些其實只限制擺放的規則：每個 column 的 gate sharing、gate-cut window、LISD sharing。少了這些，所謂「最佳擺放」可能把不同 gate net 疊在同一條 poly 上，怎麼繞都繞不出來。現在 placement-only 會保留這三組規則。

| cell | 先擺（秒） | 再繞固定擺放 | 一次全解 |
|---|---|---|---|
| NAND2_X1 | 3 | OPTIMAL 3040 | 3040 |
| OAI22_X1 | 3 | OPTIMAL 7087（修前 INFEASIBLE） | 7087 |
| MUX2_X1 | 4 | OPTIMAL 11235 | 11235 |
| AOI21_X1／AOI22_X1 | 3 | INFEASIBLE | 4983 → 5067 |
| LHQ／XOR2AOI22／DFFHQN | 4–8 | INFEASIBLE | 60 秒內 FEASIBLE／UNKNOWN |

剩下的 INFEASIBLE 是真正的可繞性問題：寬度相同、都合法的擺放裡，有些因為 gate cut 的位置而繞不出來。單純對擺放局部開窗重解（`resolve_window`，半寬）救不回來，因為壞掉的是全域的 gate 順序。這正是 agent 要學的：大 cell 一次全解太慢、先擺後繞又常常繞不通，兩者之間要靠經驗挑擺放。

### 11.1 乾淨重跑後的四組比較（2026-12-18 03:16–03:36）

舊資料搬到 `data/platform-before-placementfix`。新資料先跑 20 個探索 episode（訓練 cell 共 10 顆），再用中型測試 cell 跑四組，每組最多 10 步，qwen3:8b，context 16k。

| 變體 | 驗證通過 | 平均步數 | AOI21 | OAI22 | NOR4 | AND3 | XOR2 | 求解總時間 |
|---|---|---|---|---|---|---|---|---|
| scripted | 5/5 | 7.0 | 5067 | 7087 | 7069 | 7059 | 9224 | 145 s |
| llm_pure | 5/5 | 3.6 | 5067 | 7087 | 7069 | 7059 | 9224 | 86 s |
| llm_explicit | 5/5 | 7.0 | 5067 | 7087 | 7069 | 7059 | 9224 | 164 s |
| llm_both | 5/5 | 6.6 | 5067 | 7087 | 7069 | 7059 | 9224 | 181 s |

**這組測試分不出好壞。** 這五顆 cell 在時限內，`solve_full` 第一步就證到 OPTIMAL，之後再怎麼調都不可能更好，所以四組分數完全一樣。有大腦的兩組照著 playbook 多試了幾步（route_with_placement、dummy slot、改權重），只是多花時間。不帶大腦的那組最快收手。這不能拿來說「大腦沒用」，只說明測試題太簡單。

**真正分得出高下的 cell** 是 60 秒內 `solve_full` 證不到最佳解的那些：LHQ_X1（FEASIBLE 17286）、DFFHQN_X1、XOR2AOI22_X1、NAND2NAND2AND2OR2_X1（UNKNOWN）。這些 cell 在 60 秒內先擺後繞也都繞不出來。下一版 eval 應該換成這類 cell，加長每步時限，並把「花多少求解秒數才拿到第一個驗證過的版圖」列為主要指標。
