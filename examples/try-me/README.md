# 丟丟看：5 個電路檔

> **把這個檔案丟進第 1 站。** 然後一直按「下一站」。

這裡有 5 個電路檔（netlist）。由簡單到難。
每個都在 2026-12-25 實際跑過一次，結果記在下面。

*English: five CDL netlists, easiest first. Drop one into station 1 of the web UI, pick the FinFET
standard process, press "one-click solve". Each file was solved and verified once on 2026-12-25;
the expected results are in the table.*

---

## 怎麼做（4 步）

| 步 | 在哪裡 | 做什麼 |
|---|---|---|
| 1 | 第 1 站「放電路」 | 把 `.cdl` 檔拖進框框（或按「選擇電路檔」） |
| 2 | 第 2 站「選製程」 | 點 **FinFET 標準款**（`FinFET_4T_SH`） |
| 3 | 第 3 站「開始排版」 | 點 **一鍵求解**，再按 **啟動** |
| 4 | 第 4 站「看結果」 | 看三個勾：求解 ✔、結構 ✔、邏輯 LVS ✔ |

> 上傳時預設勾選「客戶設計（不外流）」。這份電路只在本機用，不會傳給雲端 AI。

---

## 5 個檔案

| # | 檔案 | 這是什麼 | 電晶體 | 難度 |
|---|---|---|---|---|
| 1 | [`1-inv.cdl`](1-inv.cdl) | 反相器 `INV_X1`：輸出 = 反過來的輸入 | 2 | ⭐ |
| 2 | [`2-nand2.cdl`](2-nand2.cdl) | 二輸入 NAND `NAND2_X1` | 4 | ⭐⭐ |
| 3 | [`3-aoi21.cdl`](3-aoi21.cdl) | AND-OR-反相 `AOI21_X1` | 6 | ⭐⭐⭐ |
| 4 | [`4-ao21-new.cdl`](4-ao21-new.cdl) | AND-OR `AO21_X1`。**新 cell**：引擎附的元件庫裡沒有它 | 8 | ⭐⭐⭐⭐ |
| 5 | [`5-mux2.cdl`](5-mux2.cdl) | 二選一多工器 `MUX2_X1` | 12 | ⭐⭐⭐⭐⭐ |

---

## 預期結果（2026-12-25 實測）

製程 `FinFET_4T_SH`，一鍵求解（`solve_full`），時間上限 60 秒，seed 32。

| # | cell | 狀態 | 三個勾 | 分數 | cell 寬度 | 通孔 | 線長 | 求解時間 |
|---|---|---|---|---|---|---|---|---|
| 1 | INV_X1 | OPTIMAL | ✔ ✔ ✔ | 1021 | 135 | 4 | 363 | 6.1 秒 |
| 2 | NAND2_X1 | OPTIMAL | ✔ ✔ ✔ | 3040 | 225 | 7 | 735 | 6.2 秒 |
| 3 | AOI21_X1 | OPTIMAL | ✔ ✔ ✔ | 5067 | 315 | 12 | 966 | 11.8 秒 |
| 4 | AO21_X1（新） | OPTIMAL | ✔ ✔ ✔ | 7086 | 405 | 15 | 1338 | 20.3 秒 |
| 5 | MUX2_X1 | OPTIMAL | ✔ ✔ ✔ | 11235 | 585 | 22 | 2379 | 30.3 秒 |

* 三個勾 = 求解檢查、結構檢查、邏輯 LVS。DRC 還沒接（顯示「未設定」），這是已知的缺口。
* 分數越小越好（面積、線長、通孔加起來）。
* 求解時間看機器，也看電腦忙不忙。同一台電腦 12-26 再跑第 4 個檔，約 9 秒。慢的電腦可能要兩倍時間。
* 時間上限是 60 秒，網頁的一鍵求解也一樣。第 5 個檔光求解就要約 25 秒，慢的電腦要多等一下。
* 第 4 個檔也在網頁上從第 1 站走到第 6 站實測過（12-25、12-26）：OPTIMAL、7086 分、三個勾。
* 版面圖每次可能長得不一樣，但分數應該一樣或很接近
  （原因見 [`docs/solve-reproducibility.md`](../../docs/solve-reproducibility.md)）。
* 原始紀錄：[`verified-20261225.json`](verified-20261225.json)。

### 和最佳紀錄比

第 4 站會把你的結果和「最佳紀錄」比。最佳紀錄來自平台資料庫（12-25 的副本），
很多是 AI 一步一步調參數得到的，所以一鍵求解常常差一點。

| cell | 一鍵求解 | 資料庫最佳紀錄 |
|---|---|---|
| INV_X1 | 1021 | 1020 |
| NAND2_X1 | 3040 | 2987 |
| AOI21_X1 | 5067 | 4983 |
| AO21_X1 | 7086 | 沒有紀錄（新 cell） |
| MUX2_X1 | 11235 | 10966 |

想追上最佳紀錄？在第 3 站改選 **「AI 幫我做」**，看 AI 怎麼一步一步改。

---

## 新 cell 長什麼樣

`AO21_X1` 一鍵求解的版面圖（8 顆電晶體，上排 PMOS、下排 NMOS）：

![AO21_X1 版面](../../docs/images/tryme-ao21-layout.png)

---

## 自己再驗一次（給工程師）

不碰正式資料庫，在另一個資料夾跑：

```powershell
cd services\platform
$env:PYTHONUTF8 = "1"
..\..\.venv\Scripts\python.exe ..\..\examples\try-me\verify_tryme.py $env:TEMP\tryme-check 60
```

只用引擎、不經平台：

```powershell
cd engine
$env:PYTHONUTF8 = "1"
..\.venv\Scripts\python.exe -m src.cellgen.run --preset FinFET_4T_SH --cell AO21_X1 --cdl ..\examples\try-me\4-ao21-new.cdl --output-dir $env:TEMP\ao21
```

## 自己寫一個

* 一個檔案可以有好幾個 `.SUBCKT`。
* 電晶體一行一顆：`名字 汲極 閘極 源極 基極 nmos_rvt|pmos_rvt w=… l=… nfin=2`。
* 接腳名字要是引擎認得的（輸入：`A1`、`B`、`I0`…；輸出：`Z`、`ZN`、`Y`…），
  清單在 `engine/input/pin_input_collection.json` 和 `pin_output_collection.json`。
* 註解用 `*` 開頭。
