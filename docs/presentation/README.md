# 簡報與動畫

| 檔案 | 是什麼 |
|---|---|
| [`cellgen-intro.pptx`](cellgen-intro.pptx) | 介紹簡報，18 張，每張都有中文講者備註。動畫 GIF 在投影時會動 |
| [`architecture.html`](architecture.html) | 架構動畫（可暫停、從頭播放；「減少動態」時停在完整畫面） |
| [`flywheel.html`](flywheel.html) | 資料飛輪＋精確度門檻動畫 |
| [`../images/architecture.gif`](../images/architecture.gif) | 架構動畫的 GIF（README 用） |
| [`../images/flywheel.gif`](../images/flywheel.gif) | 飛輪動畫的 GIF |
| [`../images/stations.png`](../images/stations.png)、[`station-4.png`](../images/station-4.png) | 網頁的真實截圖 |
| `build/` | **原始碼，不是輸出**：重做上面所有檔案的 5 支腳本 |

配色、字型和網頁的「站」一致（`apps/web/src/index.css`）：暖色米白底 `#faf6ee`、深灰字 `#2f2b26`、
磚紅重點色 `#9a3f22`；英數字用 Atkinson Hyperlegible，中文用微軟正黑體／Noto Sans TC。

*English: the intro deck (18 slides, Chinese speaker notes), two self-contained animated diagrams,
their GIFs, and the scripts that rebuild them. Every number on a slide is sourced below.*

---

## 怎麼重做

```powershell
# 1. 動畫 HTML（只用 Python 標準函式庫）
.venv\Scripts\python.exe docs\presentation\build\make_html.py

# 2. GIF：用本機的 Chrome／Edge 逐格截圖（playwright-core，不下載瀏覽器），再用 Pillow 組成 GIF
#    需要一個裝了 playwright-core 的 node 資料夾（NODE_PATH 指過去）
node docs\presentation\build\capture_frames.js docs\presentation\architecture.html <frames> 10 12 1280
.venv\Scripts\python.exe docs\presentation\build\frames_to_gif.py <frames> docs\images\architecture.gif 10 1280 0
node docs\presentation\build\capture_frames.js docs\presentation\flywheel.html <frames2> 10 12 1280
.venv\Scripts\python.exe docs\presentation\build\frames_to_gif.py <frames2> docs\images\flywheel.gif 10 1280 3.6

# 3. 網頁截圖：真的走一次 6 個站（上傳 4-ao21-new.cdl、求解、按「好」）
#    這會寫入一筆 episode，所以只能對「另開資料夾」的平台跑（CELLGEN_PLATFORM_DATA），不要對正式資料庫跑
node docs\presentation\build\shoot_ui.js <測試用網頁的網址> <暫存資料夾> docs\images

# 4. 簡報：最後做，因為它會放進上面的 GIF 和截圖
node docs\presentation\build\build_deck.js
```

**node 套件**（裝在 repo 外面的暫存資料夾，再用 `NODE_PATH` 指過去）：
`npm install pptxgenjs sharp jszip playwright-core`。
簡報的佈景主題顏色另外需要 `PPTX_APPLY_THEME`（指到 pptx skill 的 `scripts/apply_theme.js`）；
沒設也能做出簡報，只是 PowerPoint 的「佈景主題顏色」會是預設值。

* 動畫都在同一個 12 秒的時鐘上（SVG SMIL）。截圖時先 `pauseAnimations()`，再 `setCurrentTime(t)`，
  所以每一格都是固定的，GIF 可以重現。
* `frames_to_gif.py` 最後一個參數是起始秒數：讓 GIF 的第一格是畫好的畫面（README 預覽、PowerPoint 縮圖）。
* 簡報第 16 張的截圖：檔案存在就放進去，不存在就放「截圖待補」框。
* 截圖只動過一個地方：本機資料夾路徑。版面圖標題裡的路徑被裁掉，第 5 站的路徑被模糊。

---

## 18 張投影片

| 段落 | 投影片 |
|---|---|
| 開場 | 1 封面、2 以前卡在三個地方、3 解法（架構動畫） |
| 系統 | 4 五個元件、5 三個區、6 五條管線 |
| 飛輪 | 7 做／驗／學／用（飛輪動畫）、8 為什麼要門檻（KNS） |
| 使用者 | 9 六個站、10 給 agent 用、11 客戶設計不出門 |
| 成果 | 12 資料庫裡的東西、13 門檻真的在擋東西、14 技術、15 以前 vs 現在 |
| 下一步 | 16 Demo、17 接下來、18 結尾 |

---

## 每個數字從哪來

| 投影片 | 數字 | 來源 |
|---|---|---|
| 2 | 改規則要改 `main.py`；CFET `AOI21_X2` 跑了 403.9 秒；兩次 run 互相覆蓋 | `docs/plan.md`「Context」 |
| 2、8 | 記憶全錯 38% → 4%；全對 97%；標 UNPROVEN 11% | KNS 專案 README 的 quickstart 表（論文 run 的重播） |
| 8 | 沒有記憶 16、通用提示 53、只看次數 41、加精確度門檻 84（/100）；三個 seed 41–48% → 80–84% | 同上 |
| 7、13 | 門檻：至少 5 次、Wilson 下界 ≥ 0.8；約 16 次一致成功才過 | KNS README；`docs/status-20261225.md` §2；資料庫 `knowledge_meta.gate` |
| 10 | A2A 排 INV_X1 → 1021、三關全過；AG-UI 排 NAND2_X1 → 3040、三關全過 | 2026-12-25 用 `examples/agents/*.ps1` 實測（另開資料夾的平台，port 8011） |
| 12 | 270 episode（人 95、雲端 AI 76、地端 AI 75、自動探索 21、重播 3）；662 次求解；447 解出；398 三關全過；9 製程、48 cell | `data/platform/episodes.sqlite` 的副本（sqlite3 backup API，12-25） |
| 12、16 | 丟丟看 5 個檔：1021／3040／5067／7086／11235，都三關全過 | `examples/try-me/verified-20261225.json` |
| 16 | 第 4 站截圖：AO21_X1，7086 分、三關全過 | 12-25 16:18 用 `build/shoot_ui.js` 在 5180 的網頁上實測（資料庫是開發用副本 `data/platform-dev`） |
| 13 | 預測器：自己報 0.81；沒看過的 episode 0.62；新候選 0.38 被擋下 | 資料庫 `predictor_versions`（0.811）；隱式層 gate 12-25 的執行結果（0.621、0.379） |
| 13 | 條目下界：in-0001 0.60（10 次對 9）、pb-0062 0.44（3/3）、in-0003 0.41（8/6）、pb-0059 0.34（2/2）；通過 0 條 | 資料庫 `playbook.fired / correct / precision_lb / verified`（12-25 副本） |
| 17 | 2M0 大 cell 第一輪 19/46 | `docs/status-20261225.md` §5 |
| 17 | 夜間佇列的六步 | `docs/flywheel-design.md` §10 |
| 動畫 | 「示意」的兩個例子（16/16 → 0.81、2/5 → 0.12） | Wilson 下界公式計算，畫面上標了「示意」 |
