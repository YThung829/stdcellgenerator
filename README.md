# CellGen 平台：會自己變強的標準元件排版系統

**丟一個電路檔進來，系統自動排好版面，再用三種檢查確認它是對的。**
每做一次，系統就多學一點。人、地端 AI、雲端 AI 都走同一條路，資料不外流。

*English: an agent-native place-and-route platform for standard cells. Upload a netlist, get a
verified layout (solver, structure and logic-LVS checks). Every run is recorded as a replayable
episode and feeds a data flywheel — verified lessons, a learned predictor and fine-tuned local
weights — so the next run is better. Humans, local LLMs and cloud agents (MCP, A2A, AG-UI) share
one Action API. Customer designs stay on-prem.*

![系統架構動畫](docs/images/architecture.gif)

---

## 📌 目錄

1. [3 分鐘開始](#-3-分鐘開始)
2. [丟丟看](#-丟丟看)
3. [6 個站](#-6-個站)
4. [給 Agent 用](#-給-agent-用)
5. [架構與 5 條管線](#-架構與-5-條管線)
6. [資料飛輪](#-資料飛輪)
7. [好處](#-好處)
8. [現在的數字](#-現在的數字)
9. [用到的技術](#-用到的技術)
10. [資料夾地圖](#-資料夾地圖)
11. [常見問題與排除](#-常見問題與排除)
12. [更多文件](#-更多文件)

---

## 🚀 3 分鐘開始

**需要：** Windows 10/11、PowerShell、[Node.js LTS](https://nodejs.org)、Python 3.11
（或 [uv](https://docs.astral.sh/uv/)，它會自己裝 3.11）。第一次安裝要網路。

| 步 | 指令 | 做什麼 |
|---|---|---|
| 1 | `git clone <repo-url> STDcellgenerator` | 拿程式碼 |
| 2 | `cd STDcellgenerator` | 進資料夾 |
| 3 | `.\scripts\start.ps1 -Install` | **第一次**：檢查環境、裝全部套件、啟動 |
| 4 | `.\scripts\start.ps1` | **之後每次**：啟動 |
| 5 | `.\scripts\stop.ps1` | 停止 |

腳本會等健康檢查通過，再自動打開瀏覽器 **http://localhost:5180** 。看到「從這裡開始」和 6 個站就成功了。

> 不確定會做什麼？先跑 `.\scripts\start.ps1 -DryRun`，它只列出步驟，不真的做。
> 不想自動打開瀏覽器：加 `-NoBrowser`。`stop.ps1` 只停 `start.ps1` 開的程式，不會動到別的。
> 執行原則擋住腳本時：`powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1 -Install`。

| 網址 | 是什麼 |
|---|---|
| http://localhost:5180 | 網頁（6 個站） |
| http://localhost:8000/docs | API 說明頁 |

> 💡 想用「AI 幫我做」？另外裝 [Ollama](https://ollama.com)，再執行 `ollama pull qwen3:8b`。
> 沒有 Ollama 也能用「一鍵求解」和「我自己來」。

---

## 🎯 丟丟看

[`examples/try-me/`](examples/try-me/) 有 5 個電路檔，由簡單到難。
**把檔案丟進第 1 站，然後一直按「下一站」。**

| # | 檔案 | 電晶體 | 結果（2026-12-25 實測） |
|---|---|---|---|
| 1 | `1-inv.cdl` 反相器 | 2 | ✔✔✔ 分數 1021，6 秒 |
| 2 | `2-nand2.cdl` NAND | 4 | ✔✔✔ 分數 3040，6 秒 |
| 3 | `3-aoi21.cdl` AOI21 | 6 | ✔✔✔ 分數 5067，12 秒 |
| 4 | `4-ao21-new.cdl` AO21 **新 cell** | 8 | ✔✔✔ 分數 7086，20 秒 |
| 5 | `5-mux2.cdl` 多工器 | 12 | ✔✔✔ 分數 11235，30 秒 |

✔✔✔ = 求解、結構、邏輯 LVS 三個檢查都通過。製程 `FinFET_4T_SH`，一鍵求解。
網頁的一鍵求解最多 60 秒，時間到就停。第 5 個檔最大，慢的電腦要多等一下。
細節與「和最佳紀錄比」：[examples/try-me/README.md](examples/try-me/README.md)。

---

## 🧭 6 個站

網頁一次只做一件事。每站都回答三個問題：**要做什麼、要看什麼、東西在哪。**

| 站 | 名稱 | 做什麼 | 看什麼 |
|---|---|---|---|
| 1 | 📤 放電路 | 上傳 `.cdl` / `.sp`，或點範例 | 讀到幾顆電晶體、幾個 cell |
| 2 | 🧱 選製程 | 點一張製程卡（FinFET、CFET、QFET…） | 每種製程一句話說明 |
| 3 | ▶️ 開始排版 | 選「AI 幫我做」「一鍵求解」或「我自己來」，再按「啟動」 | 現在在做什麼（即時） |
| 4 | 👀 看結果 | 看版面圖 | 三個勾、面積、線長、和最佳紀錄比 |
| 5 | 📥 拿檔案 | 按「全部下載」 | 版面圖、版面 JSON、報告，和硬碟上的位置 |
| 6 | ✨ 教系統 | 按「好／不好」，或寫一句話 | 系統這次學到什麼 |

![6 個站的真實畫面：用 4-ao21-new.cdl 走一遍](docs/images/stations.png)

*真實畫面：把 `4-ao21-new.cdl` 從第 1 站走到第 6 站。本機資料夾路徑已遮住。*

**為閱讀困難的人設計：** 暖色米白底、深灰字（對比 ≥ 7:1）、大字、Atkinson Hyperlegible 字型、
每個術語旁邊都有「這是什麼？」、字級和行距可以調。

進階頁（原本的功能都還在）：知識庫、訓練（預測器＋微調）、實驗區、開發區、Agent 工作台、
工作紀錄、系統狀態、給 Agent 用。

---

## 🤖 給 Agent 用

三種接法，都走同一個 Action API。細節：[docs/agent-protocols.md](docs/agent-protocols.md)。
範例：[examples/agents/](examples/agents/)。

**MCP**（給 Claude、opencode 這類工具型 agent）
- 啟動：`python -m cellgen_platform.mcp_server`（stdio）。
- agent 直接呼叫排版動作：開 episode、求解、查知識。
- 設定片段：[examples/agents/mcp-config.json](examples/agents/mcp-config.json)。

**A2A**（別的 agent 把工作丟過來）
- 名片：`GET /.well-known/agent-card.json`；任務：`POST /api/platform/a2a`（JSON-RPC）。
- 方法：`message/send`、`message/stream`、`tasks/get`、`tasks/cancel`。
- 預設當成雲端呼叫者：**看不到機密設計**。範例：[a2a-demo.ps1](examples/agents/a2a-demo.ps1)。

**AG-UI**（前端即時看 AI 每一步）
- `POST /api/platform/agui`，回傳 SSE 事件流。
- 第 3 站「AI 幫我做」就是用它；CopilotKit 之類的前端也能接。
- 範例：[agui-demo.ps1](examples/agents/agui-demo.ps1)。

---

## 🏗 架構與 5 條管線

三個區，一個飛輪。所有寫入都只走一條路：**Action API**。

```
 開發區（沙盒＋opencode）   實驗區（批次＋worker）     平台（Action API）
  寫新規則積木  ─────────►  一批 cell 一起跑  ───────►  每一步都記成 episode
        ▲                                                   │
        │  知識缺口                                          ▼
        └──────────  晉升決定  ◄──  評估  ◄──  驗證：求解／結構／邏輯 LVS
                                                            │
             ┌──────────────┬──────────────┬────────────────┘
             ▼              ▼              ▼
          顯式層          隱式層          權重層
       （知識條目）      （預測器）     （微調本地模型）
             └──────────────┴──────┬───────┘
                                   ▼
               下一次的操作者：人、地端 AI、雲端 AI、自動探索
```

設計文件把資料流分成 F1–F13。合起來是 5 條大管線：

| # | 管線 | 做什麼 | 對應 |
|---|---|---|---|
| ① | **操作** | 任何操作者 → 動作 → 求解 → 驗證 → 計分 → 記成 episode | F1、F12 |
| ② | **顯式知識** | episode 結束 → 計數 → **精確度門檻** → 附編號放進下一次的簡報 | F2、F3、F4 |
| ③ | **隱式預測** | 新樣本夠了 → 重訓預測器 → 不比舊版差才上線 → 排名給 AI 參考 | F5、F6 |
| ④ | **權重** | 驗證過的例子 → QLoRA 微調地端模型 → 評估 → 過門檻才啟用 | F7、F8 |
| ⑤ | **兩區橋接** | 實驗區結果 → episode；知識缺口 → 開發區待辦；自動補資料 | F9、F10、F11 |

一直在背景跑：**一致性檢查**（F13，不變式 1、2、5、6、7）。每個出口都查**機密**（F12）。

完整設計：[docs/flywheel-design.md](docs/flywheel-design.md)。可互動的動畫：
[docs/presentation/architecture.html](docs/presentation/architecture.html)。

---

## 🔁 資料飛輪

![資料飛輪動畫](docs/images/flywheel.gif)

1. **做**：每一次排版都是一筆可重播的 episode。
2. **驗**：求解器、結構、邏輯 LVS 三關都過，才算數。
3. **學**：三層一起學。
   - **顯式層**：「遇到 X，就做 Y」的條目。要過**精確度門檻**才會被正式採用。
   - **隱式層**：小模型預測「這一步會變好還是變壞」。
   - **權重層**：用驗證過的例子微調地端模型（QLoRA）。
4. **用**：下一次的簡報、排名、模型都更好。回到 1。

### 為什麼要精確度門檻？

來自 KNS 研究（西洋棋實驗，地端 `qwen3:8b`）：

| 發現 | 數字 |
|---|---|
| AI 會照著記憶做，不管對錯 | 教訓全錯時，解題率 38% → **4%** |
| 標「未驗證，先檢查」也擋不住 | 只會多看一眼，不會拒絕（11%） |
| 只看「一起出現過」不夠 | 只看次數：41–48% |
| 加上精確度門檻 | **80–84%** |

所以平台規定：一條條目要**被驗證至少 5 次**，而且 **Wilson 下界 ≥ 0.8**，才會變成「已驗證」。
**目前 0 條通過**：大約要連續 16 次成功才夠，資料還在累積。
來源：KNS 專案 README（內部研究）、[docs/status-20261225.md](docs/status-20261225.md)。

---

## 🌟 好處

| | 以前 | 現在 |
|---|---|---|
| 🧑‍💻 誰能用 | 會改引擎程式碼的人 | 會上傳檔案的人就能用 |
| ✅ 結果可信嗎 | 自己看圖 | 三個自動檢查，每一步都留紀錄 |
| 📚 經驗 | 在某人腦袋裡 | 變成有證據的知識條目，可查、可重播 |
| 🤖 AI | 會照錯的記憶做 | 沒過精確度門檻的動作條目，不放進 AI 的簡報 |
| 🔒 機密 | 靠人記得 | 每個出口都檢查，機密不上雲、不匯出 |
| 🔌 整合 | 只有一個 GUI | MCP、A2A、AG-UI、REST 都能接 |
| 🌙 運算 | 白天跑長實驗卡住開發 | 長工作排進 19:00 後的夜間佇列 |

---

## 📊 現在的數字

來自平台資料庫（`data/platform/episodes.sqlite`，2026-12-25 的副本）：

| 項目 | 數量 |
|---|---|
| 工作紀錄（episode） | **270**（人 95、雲端 AI 76、地端 AI 75、自動探索 21、重播 3） |
| 動作與事件 | 1,346 |
| 求解次數 | 662 |
| 解出版面（OPTIMAL／FEASIBLE） | 447 |
| 全部檢查都通過 | 398 |
| 製程 × cell | 9 種製程、48 種 cell |
| 知識條目 | 161（指名動作的 119、心得 42） |
| 通過精確度門檻的條目 | **0**（最高的下界是 0.60：`in-0001`，10 次對 9 次） |
| 案例／規則／wiki 頁 | 153／63／26 |
| 預測器 | 7 個版本；換成「沒看過的 episode」來考，排序準確率 0.62 |
| 一次真實求解（INV_X1） | 分數 1021，三個檢查全過（經 AG-UI＋qwen3:8b，也經實驗區橋接） |

### 誠實說明：門檻在做事

* **精確度門檻還沒放行任何條目。** 動作條目最多只有 3 次證據（`pb-0062` 鏡像翻轉，3 次全對）。
  3 次全對的 Wilson 下界只有 0.44，離 0.8 還遠；大約要連續 16 次成功才夠。
  要靠夜間佇列和自動探索累積資料。
* **預測器的門檻抓到一個高估。** 舊版預測器報告的排序準確率是 0.81，
  但那是同一個 episode 的資料同時出現在訓練和測試裡（洩漏）。
  改用沒看過的 episode 來考，只有 **0.62**。新訓練的候選版本 v8 只有 0.38，**被門檻擋下**，繼續用原本的版本。
* 所以現在 AI 的簡報裡，**沒有任何「照著做」的動作條目**。它只會看到「不要做」的條目（AVOID）、
  相似案例，和最多 2 條標明「未驗證」的心得。

來源：資料庫副本（playbook 的 `fired / correct / precision_lb`）；預測器門檻的結果來自 2026-12-25
隱式層的 gate 執行。

---

## 🧰 用到的技術

| 層 | 技術 |
|---|---|
| 求解 | OR-Tools CP-SAT（UCSD SMTCellUCSD 2.0 引擎） |
| 後端 | Python 3.11、FastAPI、Pydantic、SQLite（append-only 事件） |
| 前端 | React 19、Vite、Tailwind CSS 4、TanStack Query |
| AI（地端） | Ollama `qwen3:8b`；權重層 QLoRA |
| AI（雲端） | 經 MCP 接入（不給機密） |
| 預測器 | scikit-learn（梯度提升樹） |
| Agent 協定 | MCP、A2A（JSON-RPC）、AG-UI（SSE） |
| 開發區 | opencode 沙盒（本機或 E2B） |
| 實驗區 | Celery worker |
| 知識檢索 | SQLite FTS5 |

---

## 🗺 資料夾地圖

```
engine/                  CP-SAT 排版引擎（單一 CLI：python -m src.cellgen.run）
services/platform/       平台：Action API、episode、知識、預測器、權重、飛輪
services/api/            後端入口：沙盒、實驗區、掛載平台 API
services/worker/         實驗區的批次 worker
apps/web/                網頁：6 個站＋進階頁
scripts/                 start.ps1（安裝／啟動）、stop.ps1（停止）、night-queue.ps1（19:00 後的長工作）
examples/try-me/         丟丟看：5 個電路檔
examples/agents/         MCP、A2A、AG-UI 範例
docs/                    設計、手冊、簡報、動畫
knowledge-native/        知識原生框架規範
tools/                   製程 IR、立體圖、規則代數
data/                    本機資料（不進 git）
```

---

## ❓ 常見問題與排除

| 問題 | 怎麼辦 |
|---|---|
| 打開 5180 是空白 | 等 10 秒再重新整理。還是空白：看 `.run\web.log`。 |
| 腳本說「平台沒有啟動成功」 | 看 `.run\api.err.log`。腳本也會列出哪個元件沒就緒、怎麼修。 |
| 「AI 幫我做」沒反應 | 確認 Ollama 在跑：`ollama list` 要看到 `qwen3:8b`。 |
| AI 做到一半按「停下來」 | 已經找到、而且通過驗證的版面會留著。 |
| 想先看夜間佇列會跑什麼 | `.\scripts\night-queue.ps1 -DryRun`。只跑幾個階段：`-Only c,d,b,a`，照你寫的順序跑。 |
| 求解一直轉 | 每次求解有時間上限：網頁和 API 都是 60 秒。時間到就會停。 |
| 中文亂碼／引擎報 `UnicodeDecodeError` | 設 `PYTHONUTF8=1`。啟動腳本已經幫你設。 |
| 埠被占用 | 網頁用 5180、API 用 8000。已經有程式在用時，腳本不會重開，直接用它。如果那不是本平台，先關掉它，再啟動一次。 |
| 第 5 站沒有 GDS／LEF | 正常。引擎現在還不會產生這兩種檔，頁面會顯示「這次沒有」。 |
| DRC 顯示「未設定」 | 正常。DRC 還沒接，要另外提供 KLayout deck（`CELLGEN_DRC_DECK`）。 |
| 我的電路會被傳到雲端嗎？ | 不會。上傳時勾「客戶設計」就只在本機用；雲端 AI、A2A、匯出都拿不到。 |
| 版面每次長得不一樣 | 正常。分數相同，幾何可能不同。見 [docs/solve-reproducibility.md](docs/solve-reproducibility.md)。 |

---

## 📚 更多文件

| 文件 | 內容 |
|---|---|
| [docs/flywheel-design.md](docs/flywheel-design.md) | 資料飛輪設計：F1–F13、API、不變式 |
| [docs/agent-protocols.md](docs/agent-protocols.md) | MCP、A2A、AG-UI 怎麼接 |
| [docs/platform-runbook.md](docs/platform-runbook.md) | 啟動、環境變數、夜間佇列 |
| [docs/engine-and-api.md](docs/engine-and-api.md) | 引擎與 API 細節（舊版 README 內容） |
| [docs/user-guide.md](docs/user-guide.md) | 每一頁的操作說明 |
| [docs/status-20261225.md](docs/status-20261225.md) | 今天的現況與缺口 |
| [docs/presentation/](docs/presentation/) | 簡報（`cellgen-intro.pptx`）、架構與飛輪動畫 |
| [knowledge-native/](knowledge-native/) | 知識原生框架規範 |

---

## English summary

- **What:** a standard-cell place-and-route platform built around one Action API. Every operation —
  by a person, a local LLM (Ollama `qwen3:8b`), a cloud agent over MCP/A2A, or an automatic explorer —
  is a replayable episode, checked by three verifiers (solver, structure, logic LVS).
- **Flywheel:** verified episodes feed three tiers: explicit knowledge entries (admitted only through a
  precision gate: support ≥ 5 and Wilson lower bound ≥ 0.8, following the KNS findings; none has passed yet), an implicit
  effect predictor (promoted only if not worse than the current one), and QLoRA weights for the local model.
- **Try it:** `.\scripts\start.ps1 -Install`, then `.\scripts\start.ps1`, open http://localhost:5180 and
  drop a file from `examples/try-me/` into station 1.
- **On-prem:** confidential designs never reach cloud models, untrusted A2A callers, or exports.
