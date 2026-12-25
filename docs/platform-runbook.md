# 平台操作手冊（Runbook）

這份文件只講：怎麼裝、怎麼開、怎麼關、怎麼看健康、資料在哪、夜間佇列、出問題怎麼辦。
設計見 [flywheel-design.md](flywheel-design.md)；每一頁怎麼用見 [user-guide.md](user-guide.md)。

所有指令都在 repo 根目錄（`D:\STDcellgenerator`）的 PowerShell 裡打。

## 1. 安裝（第一次）

需要先有：

| 東西 | 為什麼 | 去哪裡拿 |
|---|---|---|
| Python 3.11 或 `uv` | 引擎要 3.11 以上 | python.org，或 `pip install uv` |
| Node.js LTS | 網頁 | nodejs.org |
| Ollama ＋ `qwen3:8b` | AI 功能（求解不需要） | ollama.com，然後 `ollama pull qwen3:8b` |

一行安裝並啟動：

```powershell
.\scripts\start.ps1 -Install
```

它會：

1. 建 `.venv`（Python 3.11）。
2. 安裝 4 個本地套件：`engine`、`services/api`、`services/worker`、`services/platform`。
3. 在 `apps/web` 執行 `npm install`。
4. 接著做第 2 節的啟動。

只想看它會做什麼：`.\scripts\start.ps1 -Install -DryRun`。

## 2. 啟動與停止

啟動：

```powershell
.\scripts\start.ps1
```

1. 檢查 Python、Node、Ollama。
2. 開 API（port 8000）和網頁（port 5180）。
3. 等健康檢查通過。
4. 打開 http://localhost:5180/ 。

停止：

```powershell
.\scripts\stop.ps1
```

- 只停 `start.ps1` 開的程式（記在 `.run\*.pid`）。
- 別的程式不會被動到。

常用參數：

| 參數 | 意思 |
|---|---|
| `-DryRun` | 只列出步驟，不做 |
| `-NoBrowser` | 不開瀏覽器 |
| `-NoWeb -ApiPort 8001` | 只開 API，換 port（測試用） |

舊的 `.\scripts\start-platform.ps1` 還能用，它會轉給 `start.ps1`。

Linux／WSL：`scripts/start.sh [--install] [--dry-run]`，停止用 `scripts/start.sh --stop`。

## 3. 健康頁

- 網址：http://localhost:8000/api/platform/health/ready
- 網頁上：「系統狀態」那一站。

每一項都告訴你三件事：

- `ok`：好不好
- `message`：現在怎樣
- `fix`：不好的話怎麼修

| 項目 | 必要 | 不好時怎麼修 |
|---|---|---|
| db 資料庫 | 是 | 看 `.run\api.err.log` |
| engine 引擎 | 是 | 確認 `engine\` 在 |
| solver 求解器 | 是 | `.\scripts\start.ps1 -Install` |
| ollama | 否 | `ollama serve`，再 `ollama pull qwen3:8b` |
| predictor 預測器 | 否 | 多跑幾集，飛輪會自己訓練 |
| knowledge 知識庫 | 否 | — |
| verifier 驗證器 | 否 | — |
| weights 微調模型 | 否 | `.\scripts\setup-train-env.ps1` |
| experiments 實驗區 | 否 | 用 `start.ps1` 開完整 API |
| flywheel 飛輪 | 否 | 暫停中就按「繼續」 |

`ready: true`：三個必要項目都好，就可以用。

其他檢查：

| 網址 | 內容 |
|---|---|
| `GET /api/platform/flywheel/status` | 13 個資料流各自的計數、上次執行、下次什麼時候 |
| `POST /api/platform/flywheel/tick` | 立刻跑一輪 |
| `GET /api/platform/check` | 一致性檢查（不變式 1、2、5、6、7） |
| `GET /api/platform/promotions` | 所有晉升決定，和為什麼 |

命令列也可以做一致性檢查：

```powershell
cd services\platform
..\..\.venv\Scripts\python.exe -m cellgen_platform.check
```

- 有違反時，結束碼是 1。

## 4. 資料在哪

| 位置 | 內容 |
|---|---|
| `data\platform\episodes.sqlite` | 所有 episode、知識庫、預測器版本、晉升紀錄、飛輪紀錄 |
| `data\platform\wiki\` | 知識 wiki（可以手改） |
| `data\platform\models\` | 預測器模型 |
| `data\platform\exports\` | SFT／DPO 匯出 |
| `data\platform\runs\` | 每次求解的輸出 |
| `data\experiments\exp1\` | 實驗 1 |
| `data\library\<製程>\` | library_run 的紀錄、卡住的 cell |
| `data\night\<日期>\` | 夜間佇列的紀錄與 `summary.md` |
| `.run\` | `start.ps1` 開的程式的 pid 和 log |

- 換資料位置：設定 `CELLGEN_PLATFORM_DATA`。
- 機密 netlist 和機密 episode 只留在本機：
  - 不給雲端模型；
  - 不進匯出檔；
  - 一致性檢查的不變式 7 會檢查這件事。

## 5. 飛輪怎麼轉

每集結束時：

1. 知識庫先學（ingest）。
2. 飛輪記下這一集，把到期的工作排進佇列。
3. 背景一次做一件，不會卡住網頁。

| 工作 | 什麼時候 | 設定 |
|---|---|---|
| 精確度探針 | 每 10 集，或按「立即執行」 | `CELLGEN_FLYWHEEL_PRECISION_EVERY` |
| 預測器重訓（要過門檻） | 每 1 集（樣本不夠會跳過） | `CELLGEN_FLYWHEEL_PREDICTOR_EVERY` |
| LLM 補做反思 | 預設關 | `CELLGEN_FLYWHEEL_REFLECT=1` |
| 一致性檢查 | 每 25 集，或按「立即執行」 | `CELLGEN_FLYWHEEL_CHECK_EVERY` |

`CELLGEN_FLYWHEEL_AUTO` 決定背景會不會自己轉：

| 值 | 意思 |
|---|---|
| `1` | 一定自己轉 |
| `0` | 只在按「立即執行」時轉 |
| 空白（預設） | 只有主資料庫 `data\platform` 會自己轉，測試和實驗複本不會 |

## 6. 夜間佇列（19:00 以後）

白天不跑長實驗。

先看它會跑什麼（白天也可以）：

```powershell
.\scripts\night-queue.ps1 -DryRun
```

晚上開始：

```powershell
.\scripts\night-queue.ps1 -NotBefore 19:00
```

- 加了 `-NotBefore 19:00`，白天開也會等到 19:00 才開始。

| 階段 | 做什麼 | 時間上限 |
|---|---|---|
| a | 實驗 1 用最終程式碼重跑，再出報告 | 9 小時 |
| b | 權重層完整微調＋評估，過門檻才啟用 | 2 小時 |
| c | 所有到期條目的精確度探針 | 1 小時 |
| d | 預測器重訓＋門檻 | 30 分 |
| e | library_run 補卡住的 cell（FinFET_2M0_SH） | 2 小時 |
| f | 一致性檢查 | 15 分 |

階段 a 的注意事項：

- 開跑前，舊的 `runs.jsonl`、`runs-scored.json` 會搬到 `data\experiments\exp1\runs-backup-<時間>\`。
- 實驗 1 的紀錄 15 分鐘內還在更新時，代表可能還在跑，就不會重跑。
- 真的要重跑：加 `-Force`。

其他規則：

- 一個階段失敗或逾時，後面的階段照跑。
- 結果寫在 `data\night\<日期>\summary.md`。
- 每個階段的完整輸出在 `<階段>.log`。

常用參數：

| 參數 | 意思 |
|---|---|
| `-Only c,d,f` | 只跑某幾個階段 |
| `-Budget a=480` | 改某階段的上限（分鐘） |

等同的 Python 指令（在 `services\platform` 裡）：

```powershell
..\..\.venv\Scripts\python.exe -m cellgen_platform.flywheel night --dry-run
```

權重層的 GPU 訓練環境（第一次）：

```powershell
.\scripts\setup-train-env.ps1
```

- 會建立 `.venv-train`。
- 也可以沿用 `D:\kns-core\.venv-train`。

## 7. 出問題怎麼辦

| 症狀 | 原因 | 怎麼做 |
|---|---|---|
| `port 8000 已經有程式在用` | 已經開過，或別的程式佔用 | 是本平台就直接用；不是就 `-ApiPort 8001` |
| 網頁開不起來，說 5180 被佔用 | 網頁固定用 5180（API 只允許這個來源） | 關掉佔用的程式；**不要**改用 5173（那是別的 app） |
| 健康頁 `Ollama 沒開` | Ollama 沒啟動 | `ollama serve` |
| 健康頁 `沒有模型 qwen3:8b` | 模型沒下載 | `ollama pull qwen3:8b` |
| `API 開了，但平台沒有啟動成功` | 平台初始化出錯 | 看 `.run\api.err.log` 最後幾行 |
| log 或結果檔出現 `UnicodeDecodeError`、亂碼 | 中文 Windows 預設 cp950 | 一律用 `.venv` 的 Python，設 `PYTHONUTF8=1`（腳本已經設好） |
| 系統 Python 加 `-X utf8` 當掉 | 系統 Python 3.10 的問題 | 只用 `.venv\Scripts\python.exe` |
| PowerShell 說不能執行腳本 | 執行原則 | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| 一致性檢查失敗 | 資料違反不變式 | 看 `GET /api/platform/check` 列出的前 20 筆；說明在 `cellgen_platform/check.py` 開頭 |

## 8. 測試

```powershell
cd services\platform
$env:PYTHONUTF8 = "1"
..\..\.venv\Scripts\python.exe -m pytest -q tests --ignore=tests/test_engine_e2e.py
```

- 測試用假的求解器，跑完只要幾秒。
- `test_engine_e2e.py` 用真引擎，比較慢。

## 9. 進階

### 9.1 讓雲端模型（老師）接進來：MCP

```powershell
claude mcp add cellgen-platform -- D:\STDcellgenerator\.venv\Scripts\python.exe -m cellgen_platform.mcp_server
```

- API 要先開著。
- 操作者身分是 `cloud_model`，機密資料會被拒絕。

### 9.2 其他 agent

AG-UI、A2A 的入口見 [agent-protocols.md](agent-protocols.md)。

### 9.3 已知限制

- 同一設定下，引擎不保證版面相同，只保證指標。重播比對的是狀態與 objective。
- DRC 還沒接：
  - 需要 GDS 輸出和 deck（`CELLGEN_DRC_DECK`）；
  - 目前「通過驗證」只含求解器、結構、邏輯 LVS。
- 開發區沙盒需要 `opencode` CLI：
  - 安裝：`npm i -g opencode-ai`；
  - 沒裝時 API 回 503。
