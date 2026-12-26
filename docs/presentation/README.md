# 投影片與動畫

**要上台？先看 [`talk-guide.md`](talk-guide.md)。**

| 檔案 | 是什麼 |
|---|---|
| [`talk-guide.md`](talk-guide.md) | 上台怎麼講：5 分鐘版、10 分鐘版、Demo 步驟、評審可能會問的 10 題 |
| [`cellgen-intro.pptx`](cellgen-intro.pptx) | 介紹投影片，20 張加 3 張備用。每張都有中文講稿。GIF 在播放時會動 |
| [`architecture.html`](architecture.html) | 架構動畫（可暫停、從頭播放；「減少動態」時停在完整畫面） |
| [`flywheel.html`](flywheel.html) | 資料飛輪＋精確度門檻動畫 |
| [`../images/architecture.gif`](../images/architecture.gif)、[`flywheel.gif`](../images/flywheel.gif) | 上面兩個動畫的 GIF |
| [`../images/demo.gif`](../images/demo.gif)、[`demo-ai.gif`](../images/demo-ai.gif) | Demo 錄影：6 站走一遍；AI 幫我做。現場跑不動時用 |
| [`../images/stations.png`](../images/stations.png)、[`station-4.png`](../images/station-4.png) | 網頁的真實截圖 |
| `build/` | **原始碼，不是輸出**：重做上面所有檔案的 7 支腳本 |

配色、字型和網頁的「站」一致（`apps/web/src/index.css`）：暖色米白底 `#faf6ee`、深灰字 `#2f2b26`、
磚紅重點色 `#9a3f22`；英數字用 Atkinson Hyperlegible，中文用微軟正黑體／Noto Sans TC。

*English: the intro deck (20 slides plus 3 backups, Chinese speaker notes), a talk guide, two self-contained
animated diagrams, a recorded demo, and the scripts that rebuild them. Every number on a slide is sourced below.*

---

## 怎麼重做

```powershell
# 1. 動畫 HTML（只用 Python 標準函式庫）
.venv\Scripts\python.exe docs\presentation\build\make_html.py

# 2. GIF：用本機的 Chrome／Edge 逐格截圖（playwright-core，不下載瀏覽器），再用 Pillow 組成 GIF
#    需要一個裝了 playwright-core 的 node 資料夾（NODE_PATH 指過去）
node docs\presentation\build\capture_frames.js docs\presentation\architecture.html <frames> 10 12 1280
.venv\Scripts\python.exe docs\presentation\build\frames_to_gif.py <frames> docs\images\architecture.gif 10 1280 8.2
node docs\presentation\build\capture_frames.js docs\presentation\flywheel.html <frames2> 10 12 1280
.venv\Scripts\python.exe docs\presentation\build\frames_to_gif.py <frames2> docs\images\flywheel.gif 10 1280 3.6

# 3. 網頁截圖和 Demo 錄影：真的走一次 6 個站（上傳 4-ao21-new.cdl、求解、按「好」）
#    這會寫入一筆工作紀錄，所以只能對「另開資料夾」的平台跑（CELLGEN_PLATFORM_DATA），不要對正式資料庫跑
node docs\presentation\build\shoot_ui.js <測試用網頁的網址> <暫存資料夾> docs\images
node docs\presentation\build\record_demo.js <測試用網頁的網址> <frames3>
.venv\Scripts\python.exe docs\presentation\build\frames_to_gif.py <frames3> docs\images\demo.gif 1 1280 0
node docs\presentation\build\record_demo.js <測試用網頁的網址> <frames4> agent
.venv\Scripts\python.exe docs\presentation\build\frames_to_gif.py <frames4> docs\images\demo-ai.gif 1 1280 0

# 4. 重數資料庫的數字（只讀複本），貼到 build_deck.js 最上面的 FACTS，和根目錄的 README.md
.venv\Scripts\python.exe -X utf8 docs\presentation\build\count_facts.py

# 5. 投影片：最後做，因為它會放進上面的 GIF 和截圖
node docs\presentation\build\build_deck.js
```

**node 套件**（裝在 repo 外面的暫存資料夾，再用 `NODE_PATH` 指過去）：
`npm install pptxgenjs sharp jszip playwright-core`。
投影片的佈景主題顏色另外需要 `PPTX_APPLY_THEME`（指到 pptx skill 的 `scripts/apply_theme.js`）；
沒設也能做出投影片，只是 PowerPoint 的「佈景主題顏色」會是預設值。

* 動畫都在同一個 12 秒的時鐘上（SVG SMIL）。截圖時先 `pauseAnimations()`，再 `setCurrentTime(t)`，
  所以每一格都是固定的，GIF 可以重現。
* `frames_to_gif.py` 最後一個參數是起始秒數：讓 GIF 的第一格是畫好的畫面（README 預覽、PowerPoint 縮圖）。
* 會變的數字和句子（資料庫的數字、預測器、微調模型）都放在 `build_deck.js` 最上面，只改那裡。
* 截圖或 GIF 不存在時，投影片會放「截圖待補」框。交出去之前要確認沒有這種框。
* 測試用的網頁：同一個資料夾不能同時開兩個 `vite dev`。可以先 `vite build` 到暫存資料夾
  （設 `VITE_API_BASE` 指到測試用的 API），再用 `python -m http.server` 開。
* 截圖和錄影只動過兩個地方：本機資料夾路徑（裁掉或模糊），和求解的等待時間（剪短，但畫面上寫了真正的秒數）。

---

## 投影片

| 段落 | 投影片 |
|---|---|
| 開場 | 1 封面、2 這是什麼、3 以前卡在三個地方、4 解法（架構動畫）、5 新在哪裡 |
| Demo | 6 Demo 步驟、7 給人用的 6 個站、8 給 agent 用 |
| 系統 | 9 五個元件、10 五條管線 |
| 飛輪 | 11 做、驗、學、用（飛輪動畫）、12 為什麼要門檻（KNS） |
| 成果 | 13 已經累積的東西、14 門檻真的有在擋、15 實驗 1、16 客戶設計不出門、17 技術 |
| 收尾 | 18 以前和現在、19 接下來、20 結尾 |
| 備用 | 21 Demo 錄影、22 AI 錄影、23 三個區 |

---

## 每個數字從哪來

「資料庫複本」是指 `data/platform/episodes.sqlite` 用 sqlite3 backup API 複製出來的一份，只讀。

| 投影片 | 數字 | 來源 |
|---|---|---|
| 2、6 | AO21_X1：8 顆電晶體、分數 7086、三個檢查通過、約 10–20 秒 | 12-25 實測 20.3 秒（`examples/try-me/verified-20261225.json`）；12-26 用 `build/record_demo.js` 實測 9 秒 |
| 3 | 改規則要改 `main.py`；CFET `AOI21_X2` 跑了 403.9 秒；兩次結果寫進同一個資料夾 | `docs/plan.md`「Context」 |
| 3、12 | 沒有記憶 38、全對 97、全錯 4、全錯＋標未驗證 11（/100） | KNS 專案 README |
| 12、飛輪動畫 | 沒有記憶 16、通用提示 53、只看次數 41、加精確度門檻 84（/100，較難的題目）；三個 seed 41–48 → 80–84 | 同上 |
| 5、11 | 門檻：至少 5 次、Wilson 下界 ≥ 0.8 | 資料庫 `knowledge_meta.gate`；`services/platform/cellgen_platform/knowledge.py` |
| 8 | MCP 排 INV_X1 → 1021；A2A 排 INV_X1 → 1021；AG-UI 排 NAND2_X1 → 3040，三個檢查都通過 | 12-26 實測。平台是全新下載、全新安裝的一份。A2A、AG-UI 用 `examples/agents/*.ps1`，MCP 用 stdio 呼叫 `layout_cell` |
| 13 | 工作紀錄、求解、有解、通過的次數；誰做的；9 種製程、48 種 cell | 資料庫複本，時間寫在投影片上。用 `build/count_facts.py` 重數 |
| 13 | 丟丟看 5 個檔：1021／3040／5067／7086／11235，三個檢查都通過 | `examples/try-me/verified-20261225.json` |
| 14、19 | 做法重播的次數：變好、沒有變化、變差（執行出錯和作廢的不算） | 資料庫複本的 `precision_probes.outcome`，用 `build/count_facts.py` 重數。12-26 用新的判斷規則重新算過 |
| 14 | 通過門檻 0 條 | 資料庫 `playbook.verified` |
| 14 | 預測器 v11：27 題猜對 26 題（0.963）；每題都猜「可以」對 19 題 | 資料庫 `predictor_versions`（version 11 的 `eval`），12-26。27 題來自 14 筆沒看過的工作紀錄；其中 11 題的 cell 在訓練裡出現過 |
| 14 | 微調模型 v2：14 題，v2 過 12、原版過 12；贏 0、輸 1、平 11；沒過 | 資料庫 `weights_versions`（v2 的 `eval`），12-26 重新評分。12-25 20:46 曾因為算錯而放行（`promotions` 表） |
| 14 | 寫明動作的規則裡，標成「不要做」的有 10 條，9 條判錯，修正後剩 1 條（`pb-0061`）。另外 2 條「不要做」是心得，不算在裡面 | `docs/flywheel-design.md` 第 11 節；資料庫 `playbook.status` |
| 15 | 13 題：11／13／11；兩組知識相同；要改設計再重跑 | `docs/experiments/exp1-report.md`（成功率 85%／100%／85%，和最上面的「更正」） |
| 16 | A2A 送客戶設計會被拒絕（rejected） | 12-26 用 `a2a-demo.ps1 -NetlistFile` 實測 |
| 14、19 | 夜間工作 9.4 小時（12-25 19:05 到 12-26 04:29） | 夜間佇列的摘要 `data/night/20261225/`（不進 git） |
| 13、19 | 2M0 製程 46 顆過了 19 顆；12-25 晚上再試一輪沒有增加 | `docs/status-20261225.md` 第 5 節；夜間佇列的 library_run（第 2 輪 120 分鐘到時間） |
| 21、22 | 錄影：AO21 花 9 秒；AI 排 NAND2 花 53 秒 | 12-26 用 `build/record_demo.js` 錄的，畫面上有秒數 |
| 飛輪動畫 | pb-0062：試 3 次、對 3 次、下界 0.44 | 資料庫 `playbook` |
| 飛輪動畫 | 「示意」的兩個例子（16/16 → 0.81、2/5 → 0.12） | Wilson 下界公式計算，畫面上標了「示意」 |
