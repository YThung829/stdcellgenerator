# CellGen 平台：丟一個電路檔，自動排好版面

**標準元件（standard cell）是晶片的小積木。換一種製程，每顆積木都要重新排版。**
CellGen 幫你排，再幫你檢查對不對。

1. 你丟一個電路檔（`.cdl`）進來。
2. 系統自動排好電晶體和走線。
3. 三個檢查：求解、結構、邏輯 LVS。都過才算數。
4. 你拿到版面圖和報告。系統留下紀錄，從裡面學。

人用網頁。AI 和別的 agent 用 MCP、A2A、AG-UI。大家走同一個入口。客戶設計不上雲。

![真的走一次 6 個站：放電路、選製程、開始排版、看結果、拿檔案、教系統](docs/images/demo.gif)

*真實畫面，等待的時間剪短了。用的檔案是 [`4-ao21-new.cdl`](examples/try-me/4-ao21-new.cdl)，8 顆電晶體。*

**現在還做不到的：** 還不會輸出 GDS、LEF。還沒接 DRC。所以還不能直接送下線。

*English: CellGen is a place-and-route platform for standard cells. Upload a netlist and get a layout
checked by a solver, a structure check and logic LVS. People use a guided six-step web page; agents use
MCP, A2A or AG-UI; everyone goes through one Action API, and every step is recorded and replayable.
Lessons reach the AI as instructions only after they pass a precision gate. Confidential designs never go
to cloud models. Not done yet: GDS/LEF output and DRC.*

---

## 📌 目錄

1. [快速開始](#-快速開始)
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

## 🚀 快速開始

**需要：** Windows 10/11、PowerShell、[Node.js LTS](https://nodejs.org)、Python 3.11
（或 [uv](https://docs.astral.sh/uv/)，它會自己裝 3.11）。第一次安裝要下載套件，時間看你的網路。
「一鍵求解」不需要顯示卡。「AI 幫我做」有顯示卡會快很多。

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

**為閱讀困難的人設計：** 暖色米白底、深灰字（對比 ≥ 7:1）、大字、Atkinson Hyperlegible 字型。
每個術語旁邊都有「這是什麼？」。字級和行距可以調。可以唸給你聽。

進階頁（原本的功能都還在）：知識庫、訓練（預測器＋微調）、實驗區、開發區、Agent 工作台、
工作紀錄、系統狀態、給 Agent 用。

---

## 🤖 給 Agent 用

三種接法，都走同一個 Action API。細節：[docs/agent-protocols.md](docs/agent-protocols.md)。
範例：[examples/agents/](examples/agents/)。

**MCP**（給 Claude、opencode 這類工具型 agent）
- 啟動：`python -m cellgen_platform.mcp_server`（stdio）。
- 最簡單：呼叫一次 `layout_cell`，就排好一顆 cell。也可以自己開工作、求解、查知識。
- 預設當成雲端呼叫者：**看不到客戶設計**。
- 設定片段：[examples/agents/mcp-config.json](examples/agents/mcp-config.json)。

**A2A**（別的 agent 把工作丟過來）
- 名片：`GET /.well-known/agent-card.json`；任務：`POST /api/platform/a2a`（JSON-RPC）。
- 方法：`message/send`、`message/stream`、`tasks/get`、`tasks/cancel`。
- 預設當成雲端呼叫者：**看不到客戶設計**。範例：[a2a-demo.ps1](examples/agents/a2a-demo.ps1)。

**AG-UI**（前端即時看 AI 每一步）
- `POST /api/platform/agui`，回傳 SSE 事件流。
- 第 3 站「AI 幫我做」就是用它；CopilotKit 之類的前端也能接。
- 範例：[agui-demo.ps1](examples/agents/agui-demo.ps1)。

2026-12-26 實測：三種接法都各排好一顆小 cell，三個檢查都通過。

---

## 🏗 架構與 5 條管線

![系統架構動畫](docs/images/architecture.gif)

一個飛輪，加上原本的兩個區。所有寫入都只走一條路：**Action API**。
「工作紀錄」在程式裡叫 episode。

```
 開發區（沙盒＋opencode）   實驗區（批次＋worker）     平台（Action API）
  寫新規則積木  ─────────►  一批 cell 一起跑  ───────►  每一步都記成工作紀錄
        ▲                                                   │
        │  卡住的地方                                        ▼
        └─────────────────────────────────  檢查：求解／結構／邏輯 LVS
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
| ① | **操作** | 動作 → 求解 → 檢查 → 計分 → 存成工作紀錄 | F1、F12 |
| ② | **顯式知識** | 工作紀錄 → 算次數 → 重播驗證 → 過**精確度門檻**，才叫 AI 照做 | F2、F3、F4 |
| ③ | **隱式預測** | 新樣本夠了 → 重訓預測器 → 考過才上線 → 排名給 AI 參考 | F5、F6 |
| ④ | **權重** | 通過檢查的例子 → QLoRA 微調地端模型 → 和原版比 → 過門檻才啟用 | F7、F8 |
| ⑤ | **兩區橋接** | 實驗結果 → 工作紀錄；卡住的地方 → 開發區待辦；自動補資料 | F9、F10、F11 |

飛輪會自動排進去跑：**一致性檢查**（F13）。它確認紀錄可以重播、考題沒有混進訓練。
每個出口都查**客戶設計**（F12）。

完整設計：[docs/flywheel-design.md](docs/flywheel-design.md)。可互動的動畫：
[docs/presentation/architecture.html](docs/presentation/architecture.html)。

---

## 🔁 資料飛輪

![資料飛輪動畫](docs/images/flywheel.gif)

1. **做**：每一次排版都是一筆工作紀錄，可以重播。
2. **驗**：求解、結構、邏輯 LVS 都過，才算數。
3. **學**：三層一起學。
   - **顯式層**：「遇到 X，就做 Y」的條目。要過**精確度門檻**，才叫 AI 照做。
   - **隱式層**：小模型。猜「這一步會不會成功」。
   - **權重層**：用通過檢查的例子，微調地端模型（QLoRA）。
4. **用**：學到的東西，交給下一次的操作者。回到 1。

目標是越用越強。**現在每一段都接通了，但是還沒有證據說它已經變強。**

### 為什麼要精確度門檻？

來自 KNS 研究。題目是西洋棋，不是排版。模型是地端 `qwen3:8b`。

| 發現 | 數字 |
|---|---|
| AI 會照著記憶做，不管對錯 | 教訓全錯時，解題率 38% → **4%** |
| 標「未驗證，先檢查」也擋不住 | 只會多看一眼，不會拒絕（11%） |
| 只看「一起出現過幾次」不夠（較難的題目） | 41–48% |
| 加上精確度門檻（同樣的題目） | **80–84%** |

所以平台規定：一個做法要**重播至少 5 次**，而且保守估計的成功率（Wilson 下界）**≥ 0.8**，才叫 AI 照做。
大約要連續成功 16 次。**目前 0 條通過。**
來源：KNS 專案 README（內部研究）。

---

## 🌟 好處

| | 以前 | 現在 |
|---|---|---|
| 🧑‍💻 誰能用 | 會用命令列、會改設定檔的人 | 會上傳檔案的人 |
| ✅ 結果可信嗎 | 自己看圖 | 三個自動檢查，每一步都留紀錄 |
| 📚 經驗 | 在某人腦袋裡 | 有證據的知識條目，可以查 |
| 🤖 AI | 會照著錯的記憶做 | 沒過門檻的做法，不叫 AI 照做 |
| 🔒 客戶設計 | 靠人記得 | 每個出口自動檢查，不上雲、不匯出 |
| 🔌 接別的系統 | 只有命令列和桌面程式 | MCP、A2A、AG-UI、REST |
| 🌙 長時間的工作 | 白天跑，卡住開發 | 排進晚上的夜間佇列 |

還沒有量過「省下多少時間」，所以這裡不寫。

---

## 📊 現在的數字

從平台資料庫的複本數的，**2026-12-26 09:12**。重數一次：`docs/presentation/build/count_facts.py`。

| 項目 | 數量 |
|---|---|
| 工作紀錄 | **855**（程式重播測試 512、地端 AI 151、人 95、雲端 AI 76、自動探索 21） |
| 求解 | 1,459 次 |
| 有解 | 886 次 |
| 三個檢查都通過 | **743 次** |
| 製程、cell | 9 種製程、48 種 cell |
| 知識條目 | 177 條（寫明動作的 128 條、心得 49 條） |
| 通過精確度門檻的條目 | **0 條** |

有解但沒通過的 143 次：103 次只排了位置、還沒接線；37 次放寬了規則，不算合格；3 次結構檢查沒過。

### 老實說：哪些有用，哪些還不知道

* **門檻有在擋。** 系統把從紀錄裡整理出來的做法，拿去重播。到 12-26 一共 398 次。
  8 次變好，380 次沒有變化，10 次變差。所以目前 0 條通過。
* **預測器會猜「解不解得出來」。** 沒看過的 27 題，猜對 26 題。每題都猜「可以」，只會對 19 題。
  「哪一步比較好」：資料還太少，不能下結論。
* **微調模型還沒有比原版好。** 14 題裡，v2 過 12 題，原版也過 12 題。沒有過門檻，所以繼續用原版 `qwen3:8b`。
  訓練流程走得通，缺的是更多、更好的資料。
* **我們自己也算錯過。** 微調模型的分數本來算錯，12-25 晚上放行了，隔天重新評分才撤下來。
  標成「不要做」的規則本來有 10 條，其中 9 條是判錯的。
  因為每一步都有紀錄，12-26 都找出來修好了。判斷規則：[設計文件第 11 節](docs/flywheel-design.md)。
* **實驗 1 還不能下結論。** 13 題裡，沒有知識的 AI 過 11 題。有知識的兩組，過 13 題和 11 題。
  但是兩組拿到的知識其實一樣，也差 2 題，所以多對的 2 題可能只是運氣。
  「有門檻」和「沒門檻」的比較要重跑。
  報告：[docs/experiments/exp1-report.md](docs/experiments/exp1-report.md)。
* **大的 cell 還很難。** 在限制最多的 2M0 製程上，46 顆只過了 19 顆。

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
docs/                    設計、手冊、投影片、動畫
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
| 我的電路會被傳到雲端嗎？ | 上傳時預設就勾「客戶設計」。勾著就只在本機用；雲端 AI、A2A、匯出都拿不到。 |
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
| [docs/status-20261225.md](docs/status-20261225.md) | 12-25 的現況與缺口 |
| [docs/presentation/](docs/presentation/) | 介紹投影片（`cellgen-intro.pptx`）、架構與飛輪動畫、每個數字的來源 |
| [docs/presentation/talk-guide.md](docs/presentation/talk-guide.md) | 上台怎麼講：5 分鐘版、10 分鐘版、Demo 步驟、評審可能會問什麼 |
| [knowledge-native/](knowledge-native/) | 知識原生框架規範 |

---

## English summary

- **What:** a standard-cell place-and-route platform built around one Action API. Every operation —
  by a person, a local LLM (Ollama `qwen3:8b`), a cloud agent over MCP/A2A, or an automatic explorer —
  is a replayable episode with three checks (solver, structure, logic LVS). Structure and LVS are written
  separately from the solver.
- **Flywheel:** checked episodes feed three tiers: explicit knowledge entries (used as instructions only past a
  precision gate: at least 5 replays and a Wilson lower bound ≥ 0.8; none has passed yet), an implicit effect
  predictor (26 of 27 unseen steps right on "will this solve?"; ranking moves is still unproven), and QLoRA
  weights for the local model (v2 was no better than the base model, so the gate kept the base model).
  Every stage is connected; there is no evidence yet that the loop improves results.
- **Not done yet:** GDS/LEF output, DRC, and a valid gated-versus-ungated experiment.
- **Try it:** `.\scripts\start.ps1 -Install`, then `.\scripts\start.ps1`, open http://localhost:5180 and
  drop a file from `examples/try-me/` into station 1.
- **On-prem:** designs marked confidential (the default on upload) never reach cloud models, untrusted A2A
  callers, or exports.
