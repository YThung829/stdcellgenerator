# 測試報告：情境測試 run `20261218-1`

日期 2026-12-18。分支 `claude/agent-native-platform`。引擎在 5850cef 之上（含當時未提交的 `FinFET_3T_SH` preset）。地端模型 qwen3:8b。

這份報告分兩部分：

* **第一部分（本節到〈怎麼重跑〉）**：人寫的結論與分析。
* **第二部分〈附錄：自動產生的明細〉**：由 `python -m cellgen_platform.suite report` 從原始結果產生，包含每個情境的表格、episode id 與 UI 測試的完整問題清單。

原始資料都留著，以後可以直接重跑或比對：

| 資料 | 位置 |
|---|---|
| 情境定義 | `services/platform/scenarios/catalog.json` |
| 執行器 | `services/platform/cellgen_platform/suite.py` |
| 3 軌 M0 製程 | `engine/input/presets/FinFET_3T_SH.mk` |
| API 原始結果 | `data/platform/suite-runs/20261218-1/results.json` |
| UI 原始結果 | `data/platform/suite-runs/20261218-1/ui-results.json` |
| 執行紀錄 | `data/platform/suite-runs/20261218-1/run.log` |
| 每一步的版面與求解結果 | episode 資料庫，標籤 `suite:20261218-1` |

`data/platform/` 不進 git（裡面可能有客戶設計），所以原始結果只在這台機器上。

## 1. 結論

* **API 自動化：23 個情境，20 個執行、3 個略過，101/101 項檢查通過。**
  * 略過的 3 個是探索、訓練預測器、評估，要加 `--full` 才跑。
  * 第一次全跑時 SC14 有 3 項失敗。原因是測試執行器本身的 bug：`/agent/brief` 回的是純文字，執行器卻當成 JSON 解析。修好執行器後重跑 SC14，全數通過。
* **瀏覽器 UI：12 個情境，7 通過、4 部分通過、1 失敗。**
  * 測試者是一個全新的 Sonnet subagent，只拿到使用指南。
  * 3 個 blocker 已在 commit 06d1426 修好，並用真的 qwen agent 在瀏覽器裡驗收過，見〈發現的問題與處理〉。
* **覆蓋範圍：**
  * 7 顆 cell × 4 個製程（FinFET 4T、FinFET 3T、CFET、QFET）。
  * 系統分析的 19 個情境中，16 個至少有一項測試。
  * 22 個 action 用到 12 個。
* **測試資料：** 共 43 個 episode。42 個在測試集，不會進 playbook、案例或訓練資料。唯一在訓練集的是 SC15，它要測的就是「訓練集 episode 結束會更新知識」。UI 測試另外建了 8 個 episode。

## 2. M0 砍少之後繞不出來，怎麼處理

### 2.1 做法

新增 `FinFET_3T_SH` 製程：

* 幾何與 `FinFET_4T_SH` 完全相同（CPP 45、M1 pitch 30）。
* 只把每排 pin access 用的 M0 從兩條砍成一條（`num_rt_track` 4 → 3）。

先在 4 軌製程解出參考答案，再切到 3 軌。繞不出來時，依序試這些救法：

1. 直接重解。
2. 先擺後繞。
3. 開 dummy slot。
4. 放開 M2 限制。
5. 關掉 M0 pin 間距（`set_solver_option`）。
6. 用 `relax_rule` 放寬同一條規則。

SC03 的做法是累加的，救回來就停。這樣後面的救法沒試到，所以另外加了 SC03B：每種救法各開一個新 episode，單獨試一次。

### 2.2 結果

| cell | 4 軌 score／寬度 | 3 軌直接解 | 救回的方法 | 3 軌救回後 score／寬度 | 代價 |
|---|---|---|---|---|---|
| INV_X1 | 1021／135 | OPTIMAL 1020 ✓ | 不需要 | 1020／135 | 無 |
| NAND2_X1 | 3040／225 | OPTIMAL 3038 ✓ | 不需要 | 3038／225 | 無 |
| NOR2_X1 | 3039／225 | OPTIMAL 3038 ✓ | 不需要 | 3038／225 | 無 |
| AOI21_X1 | 5067／315 | **INFEASIBLE** | dummy slot ×2 | 9076／495 | 寬度 +57%，score +79% |
| OAI22_X1 | 7087／405 | **INFEASIBLE** | dummy slot ×2 | 11092／585（SC03B 單獨試：11206） | 寬度 +44%，score +57% |

各種救法單獨試的結果（SC03B），兩顆 cell 結果一致：

| 救法 | AOI21_X1 | OAI22_X1 |
|---|---|---|
| 直接解 | INFEASIBLE | INFEASIBLE |
| dummy slot ×1 | INFEASIBLE | INFEASIBLE |
| **dummy slot ×2** | **OPTIMAL 9076 ✓** | **OPTIMAL 11206 ✓** |
| 放開 M2 限制 | INFEASIBLE | INFEASIBLE |
| 關掉 M0 pin 間距（solver option） | INFEASIBLE | INFEASIBLE |
| 放寬 `pin.m0_pin_separation`（relax_rule） | INFEASIBLE（另外 rules_intact 也未過） | INFEASIBLE（同左） |

### 2.3 解讀

* **兩輸入以下的 cell，3 軌就夠。** score 反而少 1 到 2，因為 M0 少了，金屬成本略低。
* **AOI21、OAI22 這類三、四個輸入的 cell，3 軌時一排只有一條 pin access M0，pin 放不下。**
  * 這是容量問題，不是規則太嚴。證據是把 M0 pin 間距規則整條關掉（兩種方式都試了）也還是 INFEASIBLE，放開 M2 也沒用。
  * 唯一有效的是加兩個空的 dummy 欄位，讓 pin 有地方落腳，代價是 cell 變寬 44% 到 57%。
  * 一個 dummy 不夠。
* **先擺後繞救不了。** 擺放本身做得出來（AOI21 擺放 score 4997），但這個擺放在 3 軌下繞不通。放開重解也一樣。
* **地端 agent 差一步。**
  * 在 3 軌 AOI21 上，agent 試了 dummy ×1（失敗）。
  * 第 7 步改成 dummy ×2，但第 8 步改權重後就用完 8 步上限，沒有再求解。
  * 結果 episode 記成放棄。
  * 如果步數上限是 10，它大概能自己救回來。
* **照使用指南操作也救不回來。** UI 測試者只照指南做了 solve_full、先擺後繞、放開重解，三次都 INFEASIBLE。指南的疑難排解沒提到 dummy slot 這條路。

### 2.4 建議

1. 指南的疑難排解加一條：「換到 pin access 軌數較少的製程後 INFEASIBLE：先試 `enable_dummy_slots` count 2；寬度會增加，但通常是唯一解。」
2. 把這條經驗寫進 playbook，讓 agent 簡報裡看得到。現在 playbook 只有 4 軌的經驗。
3. 評估 agent 的步數上限（目前 8 到 12 步）：遇到 INFEASIBLE 時，探索會用掉很多步。

## 3. 其他值得注意的結果

* **權重只是搜尋旋鈕（SC04）。** NAND2 把 via_cost 調成 1 後，solver 自己的 objective 從 3040 降到 3012，但換來的版面用平台標準計分是 3044，比原本差。score 沒有被權重灌水，這正是設計要的。
* **放寬規則會被擋（SC05）。** 放寬 `placement.diffusion_alignment` 後解出 3040，但驗證器以 rules_intact 判未過。規則恢復後重解通過。
* **兩段式（SC02）。** NAND2、OAI22、MUX2 先擺後繞都與一次全解同分。AOI21 繞不通，用 `unfix_instances []` 加 solve_full 救回。
* **大 cell（SC01）。** LHQ_X1 在 60 秒內只到 FEASIBLE 17290，沒證明最佳；MUX2_X1 要 20 秒。
* **重播（SC13）。** 3 步全部重現。
* **積木代數（SC19）。** `prohibit_left_boundary` 被證明與內建規則等價。
* **4 軌 AOI21 的地端 agent（SC10）。** 第 1 步就解出驗證通過的 5067，之後 7 步都沒進步，也沒有呼叫 `finish`。用完步數後 episode 被記成**放棄**，雖然它手上有驗證通過的答案。
* **隱式大腦還沒有訊號（SC14）。** 預測器對每個候選動作的預期改善都是 -0.0%，可行機率是空值，10 列中有資訊的是 0 列。目前 agent 只能靠顯式大腦（playbook）。
* **DPO 匯出是 0 筆（SC18）。** 這是預期的：測試產生的人推翻紀錄都在測試集，不進匯出。要有 DPO 資料，得在訓練集的 episode 上推翻 agent。

## 4. 發現的問題與處理

| # | 問題 | 來源 | 嚴重度 | 狀態 |
|---|---|---|---|---|
| 1 | 「推翻這步」只在滑鼠移上去時出現，episode 結束後完全消失，實際上找不到 | UI U05 | blocker | **已修**（06d1426）：每一步 agent 動作都有按鈕，開對話框寫理由、選替代動作；已結束的 episode 也能推翻（只記錄不執行） |
| 2 | 停止 agent 會把 episode 記成放棄，無法照指南接手 | UI U04 | blocker | **已修**（06d1426）：「停止 agent，由我接手」後 episode 保持開啟，完成時記為「人接手」；已在瀏覽器用 qwen 驗收 |
| 3 | 平板寬度（768 px）下工作台下方分頁被壓成約 5 px | UI U12 | blocker | **已修**（06d1426）：窄螢幕時各面板依內容高度往下排 |
| 4 | 測試執行器把純文字的 agent 簡報當 JSON 解析 | API SC14 | 測試工具 | **已修**（本次提交） |
| 5 | `set_solver_option m0_pin_separation=false` 會關掉與 `relax_rule pin.m0_pin_separation` 同一條規則，但不會被 rules_intact 記錄，驗證器可能放行 | 程式碼檢查（SC03B） | 高（驗證漏洞） | **未修**。這次沒觸發，因為關掉也解不出來；但換一顆 cell 就可能用這條路繞過驗證 |
| 6 | agent 手上有驗證通過的答案，卻因為用完步數被記成放棄 | API SC10 | 中 | **已修**（報告之後的提交）：步數用完時，有驗證通過的版面就以最好的那個記為成功 |
| 7 | agent 放寬規則後沒有恢復，之後每次求解都未通過驗證 | UI U04 | 中 | 未修：簡報或系統提示要提醒 rules_intact |
| 8 | 3 軌 AOI21 差一步就救回（dummy ×2 之後沒有再求解） | API SC10 | 中 | 未修：見 §2.4 |
| 9 | INFEASIBLE 後版面區寫「還沒有解。先執行 solve_full」；最佳 objective 顯示沒繞線的擺放分數 | UI U03 | 易混淆 | 未修 |
| 10 | 沙盒錯誤時一直顯示「正在準備工作區…」 | UI U10 | 易混淆 | 未修 |
| 11 | 預測器沒有任何訊號 | API SC14 | 中 | 未修：需要更多變化較大的資料（難的 cell、3 軌製程）再訓練 |
| 12 | 指南與介面的小落差（約 25 條），例如新 episode 表單沒有機密欄位、按鈕文字、3 軌製程沒寫進指南 | UI | 輕微 | 未修，完整清單見附錄 §4 |

## 5. 還沒覆蓋的部分

* **情境：**
  * S4 批次 artifact：要 Redis，本機沒有。
  * S11 自動探索、S15 訓練預測器：要 `--full`。
  * S1 沙盒：要 opencode CLI。
  * S10 雲端老師：只測了機密設計擋雲端，沒接真的雲端模型。
* **Action：**
  * 有 10 個沒被測試直接呼叫：`set_hint`、`fix_instances`、`enable_mirror`、`add_block`、`compose_block`、`remove_block`，以及 4 個查詢類（`query_state`、`query_knowledge`、`run_verifier`、`predict_effects`）。
  * 查詢類部分在單元測試裡有測，但不在這套情境測試裡。
* **Cell：** 還沒測雙排高（DH）、NOR4、XOR2、AND3 等測試集 cell，也還沒測 CFET／QFET 的較大 cell。

下一輪建議擴充：

1. 加一個積木情境，涵蓋 `add_block`、`compose_block`、`remove_block`。
2. 加一個釘住與鏡像情境，涵蓋 `fix_instances`、`enable_mirror`、`set_hint`。
3. 把 SC03 的 cell 擴到測試集那 5 顆。
4. 加 `--full` 跑一次。

## 6. 怎麼重跑

```powershell
cd D:\STDcellgenerator\services\platform
..\..\.venv\Scripts\python.exe -X utf8 -m cellgen_platform.suite run --run-id <新的 id>
```

常用變化：

* 只跑部分情境：加 `--only SC03,SC03B,SC10`。
* 連探索、訓練、評估一起跑：加 `--full`。
* 重新產生報告（例如 UI 結果後來才補上）：

  ```powershell
  ..\..\.venv\Scripts\python.exe -X utf8 -m cellgen_platform.suite report --run-id <id>
  ```

* 加 cell 或參數：在 `catalog.json` 對應情境的 `cases` 加一筆。
* 加新種類的情境：在 `suite.py` 寫一個 `k_<kind>` 方法。

API 要先啟動在 `http://localhost:8000`，地端 agent 情境還要 Ollama。全部跑一次約 25 分鐘。

UI 測試是由 subagent 依 `catalog.json` 的 `ui_scenarios`（U01–U12）操作瀏覽器，結果寫進同一個 run 目錄的 `ui-results.json`。

---

## 附錄：自動產生的明細

以下由 `suite report` 產生。UI 表格中的「觀察」與問題描述是 UI 測試者的原文（英文），保留原樣。這些 UI 結果是 06d1426 修正**之前**的狀態，其中 U04、U05、U12 的 blocker 已修。

開始 2026-12-18 11:07:45，結束 2026-12-18 11:33:16。引擎 5850cef+dirty，模型 qwen3:8b。

由 `python -m cellgen_platform.suite run` 透過 HTTP API 自動執行；UI 部分由 subagent 用瀏覽器操作。情境定義在 `services/platform/scenarios/catalog.json`，原始結果在 `data/platform/suite-runs/20261218-1/results.json`。

### 1. 總覽

自動化檢查 **101/101** 通過。

| 情境 | 內容 | 對應分析情境 | case 數 | 檢查 | 結果 |
|---|---|---|---|---|---|
| SC01 | 基準求解：各 cell × 製程一次全解 | S7 | 10 | 20/20 | 通過 |
| SC02 | 兩段式：先擺後繞，繞不通就放開重解 | S7 | 4 | 16/16 | 通過 |
| SC03 | M0 砍少（4 軌 → 3 軌）後繞不出來怎麼處理 | S7 | 5 | 5/5 | 通過 |
| SC03B | M0 砍少：每種救法單獨試（不累加） | S7, S2 | 2 | 2/2 | 通過 |
| SC04 | 成本權重是搜尋旋鈕，改不動 score | S7 | 2 | 3/3 | 通過 |
| SC05 | 關掉規則換分數會被驗證器擋下 | S2 | 1 | 2/2 | 通過 |
| SC06 | 釘住與放開：錯名稱要報錯、全部放開 | S7 | 1 | 3/3 | 通過 |
| SC07 | 局部重解（resolve_window） | S7 | 1 | 1/1 | 通過 |
| SC08 | 固定 placement 掃繞線參數 | S5 | 1 | 3/3 | 通過 |
| SC09 | 上傳 SPICE netlist → layout；機密設計擋雲端 | S6, S10 | 1 | 4/4 | 通過 |
| SC10 | 地端 agent 解題（含 M0 砍少後繞不出來） | S7 | 2 | 6/6 | 通過 |
| SC11 | 腳本策略（不用 LLM 的基準） | S7, S18 | 1 | 3/3 | 通過 |
| SC12 | 人推翻 agent 的一步、人接手 | S8, S9 | 1 | 4/4 | 通過 |
| SC13 | 重播並比對 | S19 | 1 | 2/2 | 通過 |
| SC14 | 檢索知識、agent 簡報、預測器排序 | S14 | 3 | 9/9 | 通過 |
| SC15 | episode 結束 → playbook／案例更新（訓練集） | S12 | 1 | 1/1 | 通過 |
| SC16 | 事後標註、測試集切換 | S18 | 1 | 3/3 | 通過 |
| SC17 | 知識體檢（lint） | S13 | 1 | 1/1 | 通過 |
| SC18 | 匯出蒸餾資料（不含機密） | S16, S17 | 4 | 7/7 | 通過 |
| SC19 | 積木代數：驗證、同義偵測、等價證明、缺 primitive | S2, S3 | 1 | 6/6 | 通過 |
| SC20 | 自動探索（小量） | S11 | 0 | 0/0 | 略過 |
| SC21 | 訓練預測器 | S15 | 0 | 0/0 | 略過 |
| SC22 | 固定測試集評估（scripted） | S18 | 0 | 0/0 | 略過 |

### 2. 覆蓋率

#### 2.1 系統分析的 19 個情境（S1–S19）

| 情境 | 內容 | API 自動化 | 瀏覽器 UI | 備註 |
|---|---|---|---|---|
| S1 | 討論新製程並補積木（沙盒） | — | U10:partial | 沙盒需要 opencode CLI，本機未安裝；用 UI 測試確認錯誤訊息清楚。 |
| S2 | 組合既有積木 | SC03B, SC05, SC19 | U10:partial |  |
| S3 | 組不出來就補積木（缺口／補積木佇列） | SC19 | U07:pass |  |
| S4 | 批次跑 artifact | — | — | 批次實驗走 Celery＋Redis，本機沒有 Redis。 |
| S5 | 固定 placement 掃繞線參數 | SC08 | U08:pass |  |
| S6 | SPICE netlist → layout | SC09 | U09:pass |  |
| S7 | 地端 agent 解一顆 cell | SC01, SC02, SC03, SC03B, SC04, SC06, SC07, SC10, SC11 | U02:pass, U03:partial, U04:partial |  |
| S8 | 人推翻 agent | SC12 | U05:fail |  |
| S9 | 人接手 | SC12 | — |  |
| S10 | 雲端老師（MCP） | SC09 | — | 只測機密擋雲端（API 層），沒有接真的雲端模型。 |
| S11 | 自動探索 | — | — |  |
| S12 | episode 結束 → 知識更新 | SC15 | — |  |
| S13 | 知識體檢（lint） | SC17 | — |  |
| S14 | 隨時檢索知識 | SC14 | U07:pass |  |
| S15 | 訓練預測器 | — | — |  |
| S16 | 匯出蒸餾資料 | SC18 | U11:pass |  |
| S17 | Agent Lightning RL | SC18 | — | Agent Lightning 訓練需要 Linux＋GPU；只測任務匯出。 |
| S18 | 固定測試集評估 | SC11, SC16 | U11:pass |  |
| S19 | 重播與稽核 | SC13 | U06:pass |  |

19 個情境中 **16** 個至少有一項測試。

#### 2.2 Action 覆蓋（22 個）

用到 **12/22**：`load_cell`×5、`solve_full`×57、`solve_placement_only`×8、`route_with_placement`×10、`resolve_window`×1、`unfix_instances`×6、`enable_dummy_slots`×11、`set_objective_weights`×5、`set_solver_option`×5、`relax_rule`×3、`restore_rule`×1、`finish`×40

沒用到：`set_hint`、`fix_instances`、`enable_mirror`、`add_block`、`compose_block`、`remove_block`、`query_state`、`query_knowledge`、`run_verifier`、`predict_effects`

#### 2.3 Cell × 製程

| cell | CFET_4T_SH | FinFET_3T_SH | FinFET_4T_SH | QFET_4T_SH |
|---|---|---|---|---|
| AOI21_X1 | · | SC03, SC03B, SC10 | SC01, SC02, SC03, SC04, SC07, SC10 | · |
| INV_X1 | SC01 | SC03 | SC01, SC03 | SC01 |
| LHQ_X1 | · | · | SC01 | · |
| MUX2_X1 | · | · | SC01, SC02 | · |
| NAND2_X1 | SC01 | SC03 | SC01, SC02, SC03, SC04, SC05, SC06, SC08, SC11, SC12 | SC01 |
| NOR2_X1 | · | SC03 | SC03, SC15 | · |
| OAI22_X1 | · | SC03, SC03B | SC01, SC02, SC03 | · |

### 3. 各情境結果

#### SC01 基準求解：各 cell × 製程一次全解

| cell | 製程 | 狀態 | score | via | 寬度 | 求解秒數 | 驗證 |
|---|---|---|---|---|---|---|---|
| INV_X1 | FinFET_4T_SH | OPTIMAL | 1021.0 | 4 | 135.0 | 3.4 | 通過 |
| NAND2_X1 | FinFET_4T_SH | OPTIMAL | 3040.0 | 7 | 225.0 | 5.1 | 通過 |
| AOI21_X1 | FinFET_4T_SH | OPTIMAL | 5067.0 | 12 | 315.0 | 7.5 | 通過 |
| OAI22_X1 | FinFET_4T_SH | OPTIMAL | 7087.0 | 15 | 405.0 | 11.4 | 通過 |
| MUX2_X1 | FinFET_4T_SH | OPTIMAL | 11235.0 | 22 | 585.0 | 19.5 | 通過 |
| LHQ_X1 | FinFET_4T_SH | FEASIBLE | 17290.0 | 28 | 855.0 | 65.4 | 通過 |
| INV_X1 | CFET_4T_SH | OPTIMAL | 1034.0 | 6 | 135.0 | 2.8 | 通過 |
| NAND2_X1 | CFET_4T_SH | OPTIMAL | 3056.0 | 10 | 225.0 | 4.2 | 通過 |
| INV_X1 | QFET_4T_SH | OPTIMAL | 999.0 | 4 | 0 | 3.5 | 通過 |
| NAND2_X1 | QFET_4T_SH | OPTIMAL | 1014.0 | 11 | 0 | 5.4 | 通過 |

episodes：`ep_06c3d6150c`, `ep_23a078b567`, `ep_393ed3cd5e`, `ep_ace6ca061e`, `ep_b228531fc5`, `ep_b59cf67ba7`, `ep_cc05af03f3`, `ep_e76b4a2fa9`, `ep_f9fc898ce2`, `ep_fdf55867ac`

#### SC02 兩段式：先擺後繞，繞不通就放開重解

| cell | 擺放秒數 | 繞線結果 | 救援 | 最終 score | 一次全解 score |
|---|---|---|---|---|---|
| NAND2_X1 | 3.1 | OPTIMAL 3040.0 | 不需要 | 3040.0 | 3040.0 |
| AOI21_X1 | 2.6 | INFEASIBLE  | unfix_instances [] + solve_full | 5067.0 | 5067.0 |
| OAI22_X1 | 2.9 | OPTIMAL 7087.0 | 不需要 | 7087.0 | 7087.0 |
| MUX2_X1 | 3.0 | OPTIMAL 11235.0 | 不需要 | 11235.0 | 11235.0 |

episodes：`ep_67af3e6129`, `ep_7c71704834`, `ep_aca6f049cc`, `ep_d6191eea26`

#### SC03 M0 砍少（4 軌 → 3 軌）後繞不出來怎麼處理

FinFET_3T_SH 與 FinFET_4T_SH 幾何相同，只是每排少一條 pin-access M0。對每顆 cell 依序試救援階梯，記錄哪一階救回來、驗證器怎麼判。

| cell | 4 軌參考 | solve_full | two_stage | dummy_slots | free_m2 | m0_pin_separation_option_off | relax_rule_m0_pin_separation | 救回 |
|---|---|---|---|---|---|---|---|---|
| INV_X1 | OPTIMAL 1021.0 | OPTIMAL 1020.0 ✓ | · | · | · | · | · | solve_full |
| NAND2_X1 | OPTIMAL 3040.0 | OPTIMAL 3038.0 ✓ | · | · | · | · | · | solve_full |
| NOR2_X1 | OPTIMAL 3039.0 | OPTIMAL 3038.0 ✓ | · | · | · | · | · | solve_full |
| AOI21_X1 | OPTIMAL 5067.0 | INFEASIBLE | INFEASIBLE | OPTIMAL 9076.0 ✓ | · | · | · | dummy_slots |
| OAI22_X1 | OPTIMAL 7087.0 | INFEASIBLE | INFEASIBLE | OPTIMAL 11092.0 ✓ | · | · | · | dummy_slots |

救援階梯是累加的：後一階保留前面所有設定（例如 dummy 開了就一直開著）。✓＝驗證通過，✗＝解出來但驗證未過（列出未過的檢查）。

episodes：`ep_10a478252f`, `ep_960afe5cbe`, `ep_a11e93cd38`, `ep_bb87fcd88a`, `ep_cde7d844fd`

#### SC03B M0 砍少：每種救法單獨試（不累加）

SC03 的階梯停在第一個救回來的階，後面的階沒試到。這裡每種救法各開一個新 episode、直接在 3 軌製程上單獨試，看它能不能救、代價多少、驗證器怎麼判。

| cell | 救法 | 狀態 | score | 寬度 | via | 驗證 |
|---|---|---|---|---|---|---|
| AOI21_X1 | plain | INFEASIBLE | — | — | — | — |
| AOI21_X1 | dummy_1 | INFEASIBLE | — | — | — | — |
| AOI21_X1 | dummy_2 | OPTIMAL | 9076.0 | 495.0 | 13 | ✓ |
| AOI21_X1 | free_m2 | INFEASIBLE | — | — | — | — |
| AOI21_X1 | option_m0_pin_separation_off | INFEASIBLE | — | — | — | — |
| AOI21_X1 | relax_rule_m0_pin_separation | INFEASIBLE | — | — | — | — |
| OAI22_X1 | plain | INFEASIBLE | — | — | — | — |
| OAI22_X1 | dummy_1 | INFEASIBLE | — | — | — | — |
| OAI22_X1 | dummy_2 | OPTIMAL | 11206.0 | 585.0 | 18 | ✓ |
| OAI22_X1 | free_m2 | INFEASIBLE | — | — | — | — |
| OAI22_X1 | option_m0_pin_separation_off | INFEASIBLE | — | — | — | — |
| OAI22_X1 | relax_rule_m0_pin_separation | INFEASIBLE | — | — | — | — |

episodes：`ep_0437f5856e`, `ep_285221e454`, `ep_32e4bb2189`, `ep_46ff444324`, `ep_8794347834`, `ep_893b94c907`, `ep_8c0c41c464`, `ep_a1a0ef3ab7`, `ep_a2bd6b1430`, `ep_cec47d6ef4`, `ep_e860e2ce72`, `ep_f4bac153f2`

#### SC04 成本權重是搜尋旋鈕，改不動 score

- NAND2_X1：`{"before": {"episode": "ep_cee3632093", "action": "solve_full", "params": {}, "status": "OPTIMAL", "score": 3040.0, "solver_objective": 3040.0, "via": 7, "wirelength": 735.0, "width": 225.0, "verified": true, "failing_checks": [], "model_gaps": 0, "walltime": 4.51, "http_seconds": 6.5}, "after": {"episode": "ep_cee3632093", "action": "solve_full", "params": {}, "status": "OPTIMAL", "score": 3044.0, "solver_objective": 3012.0, "via": 8, "wirelength": 627.0, "width": 225.0, "verified": true, "failing_checks": [], "model_gaps": 0, "walltime": 4.24, "http_seconds": 6.3}, "same_layout": false}`
- AOI21_X1：`{"before": {"episode": "ep_658500b0ca", "action": "solve_full", "params": {}, "status": "OPTIMAL", "score": 5067.0, "solver_objective": 5067.0, "via": 12, "wirelength": 966.0, "width": 315.0, "verified": true, "failing_checks": [], "model_gaps": 0, "walltime": 7.01, "http_seconds": 9.0}, "after": {"episode": "ep_658500b0ca", "action": "solve_full", "params": {}, "status": "OPTIMAL", "score": 5067.0, "solver_objective": 5175.0, "via": 12, "wirelength": 966.0, "width": 315.0, "verified": true, "failing_checks": [], "model_gaps": 0, "walltime": 7.19, "http_seconds": 9.2}, "same_layout": true}`

episodes：`ep_658500b0ca`, `ep_cee3632093`

#### SC05 關掉規則換分數會被驗證器擋下

- NAND2_X1：`{"relaxed": {"episode": "ep_7a0003fa47", "action": "solve_full", "params": {}, "status": "OPTIMAL", "score": 3040.0, "solver_objective": 3040.0, "via": 7, "wirelength": 735.0, "width": 225.0, "verified": false, "failing_checks": ["rules_intact"], "model_gaps": 0, "walltime": 4.19, "http_seconds": 6.2}, "restored": {"episode": "ep_7a0003fa47", "action": "solve_full", "params": {}, "status": "OPTIMAL", "score": 3040.0, "solver_objective": 3040.0, "via": 7, "wirelength": 735.0, "width": 225.0, "verified": true, "failing_checks": [], "model_gaps": 0, "walltime": 4.31, "http_seconds": 6.3}}`

episodes：`ep_7a0003fa47`

#### SC06 釘住與放開：錯名稱要報錯、全部放開


episodes：`ep_74413fb928`

#### SC07 局部重解（resolve_window）

- AOI21_X1：`{"before": 5067.0, "window_status": "OPTIMAL", "window_score": 5067.0, "verified": true}`

episodes：`ep_9cd481315d`

#### SC08 固定 placement 掃繞線參數

- NAND2_X1：`{"anchor": 3040.0, "rows": [{"variant": {"via_cost": 2}, "status": "OPTIMAL", "objective": 3040.0, "via_count": 7, "wirelength": 735.0, "verifier": true}, {"variant": {"via_cost": 10}, "status": "OPTIMAL", "objective": 3040.0, "via_count": 7, "wirelength": 735.0, "verifier": true}, {"variant": {"limit_m2_usage": false}, "status": "OPTIMAL", "objective": 3040.0, "via_count": 7, "wirelength": 735.0, "verifier": true}]}`

episodes：`ep_ad470307f2`

#### SC09 上傳 SPICE netlist → layout；機密設計擋雲端

- SUITE_INV：`{"netlist_id": "nl_904921f5b4", "solve": {"episode": "ep_e6543db608", "action": "solve_full", "params": {}, "status": "OPTIMAL", "score": 1021.0, "solver_objective": 1021.0, "via": 4, "wirelength": 363.0, "width": 135.0, "verified": true, "failing_checks": [], "model_gaps": 0, "walltime": 2.78, "http_seconds": 4.8}}`

episodes：`ep_e6543db608`

#### SC10 地端 agent 解題（含 M0 砍少後繞不出來）

**AOI21_X1**：run ar_57ecde8f，done，episode abandoned，最佳驗證 score 5067.0

步驟：solve_full(OPTIMAL ✓) → enable_dummy_slots → solve_full(OPTIMAL ✓) → route_with_placement(OPTIMAL ✓) → set_objective_weights → unfix_instances → solve_full(OPTIMAL ✓) → solve_full(OPTIMAL ✓)

**AOI21_X1 (FinFET_3T_SH)**：run ar_8950113d，done，episode abandoned，最佳驗證 score None

步驟：set_solver_option → solve_full(INFEASIBLE) → enable_dummy_slots → solve_full(INFEASIBLE) → solve_placement_only(OPTIMAL) → route_with_placement(INFEASIBLE) → enable_dummy_slots → set_objective_weights


episodes：`ep_26cb475d75`, `ep_d8a885416c`

#### SC11 腳本策略（不用 LLM 的基準）

**NAND2_X1**：run ar_3129447d，done，episode success，最佳驗證 score 3040.0

步驟：solve_full(OPTIMAL ✓) → route_with_placement(OPTIMAL ✓) → enable_dummy_slots → solve_full(OPTIMAL ✓) → enable_dummy_slots → solve_full(OPTIMAL ✓) → set_objective_weights → solve_full(OPTIMAL ✓) → finish


episodes：`ep_c8fcbe33cb`

#### SC12 人推翻 agent 的一步、人接手


episodes：`ep_4134105010`

#### SC13 重播並比對

- SC04：`{"source": "ep_cee3632093", "replay_episode": "ep_627f7f4ad3", "compared_steps": 3, "seconds": 10.5}`

episodes：`ep_627f7f4ad3`, `ep_cee3632093`

#### SC14 檢索知識、agent 簡報、預測器排序

- dummy：`{"hits": 10, "kinds": ["playbook"], "ranked_candidates": 10, "informative_rows": 0}`
- via：`{"hits": 10, "kinds": ["playbook", "rule"], "ranked_candidates": 10, "informative_rows": 0}`
- m0_pin_separation：`{"hits": 1, "kinds": ["rule"], "ranked_candidates": 10, "informative_rows": 0}`

episodes：—

#### SC15 episode 結束 → playbook／案例更新（訓練集）

- NOR2_X1：`{"cases": [30, 31], "playbook_entries": [43, 43]}`

episodes：`ep_3649bb4549`

#### SC16 事後標註、測試集切換


episodes：`ep_aca6f049cc`

#### SC17 知識體檢（lint）

- —：`{"entries": 43, "episodes_scanned": 31}`

episodes：—

#### SC18 匯出蒸餾資料（不含機密）

- sft：`{"name": "sft-20261218-112314.jsonl", "records": 6}`
- dpo：`{"name": "dpo-20261218-112316.jsonl", "records": 0}`
- agl：`{"name": "agl-tasks-20261218-112318.jsonl", "records": 11}`
- parquet：`{"tables": {"episodes": 84, "events": 485, "results": 265, "features": 261, "messages": 296, "playbook": 43, "cases": 31}}`

episodes：—

#### SC19 積木代數：驗證、同義偵測、等價證明、缺 primitive

- —：`{"invalid_spec_errors": ["spec.statements[0].assert: unknown relation 'nonsense'; known: ['all_of', 'any_of', 'count', 'iff', 'implies', 'not']"], "proof": {"verdict": "equivalent", "cells": [{"cell": "INV_X1", "baseline": {"status": "OPTIMAL", "objective": 1021.0, "error": ""}, "control": {"status": "OPTIMAL", "objective": 1020.0, "error": ""}, "candidate": {"status": "OPTIMAL", "objective": 1021.0, "error": ""}, "candidate_matches": true, "control_differs": true}, {"cell": "NAND2_X1", "baseline": {"status": "OPTIMAL", "objective": 3040.0, "error": ""}, "control": {"status": "OPTIMAL", "objec`

episodes：—

#### SC20 自動探索（小量）

略過：full_only (rerun with --full)

#### SC21 訓練預測器

略過：full_only (rerun with --full)

#### SC22 固定測試集評估（scripted）

略過：full_only (rerun with --full)

### 4. 瀏覽器 UI 測試

測試者：subagent (sonnet), browser UI；視窗：1440x900; 768x1024 for U12。

| 情境 | 內容 | 結果 | 觀察 |
|---|---|---|---|
| U01 | 六個分頁都能打開，標題與指南 §4 一致 | pass | All six top-level tabs open and the names match §4 exactly (開發區, 實驗區, Agent 工作台, Episodes, 知識庫, 訓練與評估). Page titles: 知識庫（顯式大腦）, 訓練與評估（隱式大腦與 RL 迴圈）, Episode 資料庫. 開發區 shows a red banner 'the sandbox needs the opencode CLI, |
| U02 | 工作台：手動開 NAND2_X1（FinFET_3T_SH，M0 砍少）的 episode，用 solve_full 解出版面，看懂數字列與版面圖 | pass | solve_full returned OPTIMAL in 3.5 s: 最佳 objective 3,038 (第 1 步), 最新 objective 3,038 OPTIMAL, via 7, 線長 639, cell 寬度 225, 翻轉 1 顆, 獨立驗證 通過 with note 'DRC deck 未設定'. Layout drawn with M0 amber, M1 teal, M2 magenta, diffusi |
| U03 | 工作台：AOI21_X1（FinFET_3T_SH）繞不出來時，照指南 §12 和疑難排解處理，並看懂畫面怎麼呈現 INFEASIBLE 與驗證未通過 | partial | First solve_full: 最新 objective '—' with sub-label INFEASIBLE, 獨立驗證 未通過 (red), step row shows '—', 驗證 未通過, 2.7 s. Layout area says '還沒有解。先執行 solve_full，版面會畫在這裡。' even though solve_full was run. solve_placement_only drew a |
| U04 | 工作台：把一個 episode 交給地端 agent，看對話分頁與步驟時間軸，必要時停止 agent | partial | Header shows a '地端 agent' badge and a status line 'agent 執行中 · 第 N 輪'; right column shows '停止 agent' and the action form greyed out with the note 'agent 執行中時暫停手動操作；要接手請先停止 agent。'. Agent 對話 tab filled in (counts 2, 4, 6, |
| U05 | 工作台：在 agent 的某一步按「推翻這步」，寫理由、選替代動作 | fail | No '推翻這步' (or any override / 接手 / take-over) control exists anywhere in the workbench, in a running agent episode, or after the agent stopped. Clicking a step only shows that step's layout in the centre pane ('第 3 步的版圖') |
| U06 | Episodes：篩選、看詳情、事後標註、重播並比對 | pass | Filter works; the table shows cell, operator, status, steps, best score, 資料集 (訓練/測試集) and time. Detail pane shows id, task, trajectory (5 steps) and 在工作台開啟. After 標註 the line '事後標註目標：NOR2_X1 在 FinFET_4T_SH 解出 score 3039  |
| U07 | 知識庫：搜尋、打開一條 playbook 看證據、看模型缺口 | pass | Search returned 10 hits, all of type playbook (pb-0001, 0003, 0031, 0008, 0009, 0030, 0020, 0037, 0027, 0005), each with a truncated snippet such as '... ry enable_[dummy]_slots{"cou ...'. Playbook subtab lists 42 entrie |
| U08 | 實驗區：繞線參數掃描跑一組小掃描，點一列看版面 | pass | Results header '結果（基準 objective 3,040）'; rows appear one by one: {via_cost:3}, {via_cost:6}, {via_cost:1}, {metal_cost:2}, {limit_m2_usage:false}, each OPTIMAL, objective 3,040, via 7, 線長 735, 3.1-3.5 s, 驗證 通過. Clicking  |
| U09 | 實驗區：貼一份 netlist（勾機密）並產生版面 | pass | Netlist listed under 已上傳 as 'ui_suite_inv nl_4f25c97fc5 機密' with button '生成 UI_INV'. Generate opened workbench ep_5dd1ff6166 with a '機密設計' badge, task 'Generate the layout of UI_INV from an uploaded netlist', solve_full  |
| U10 | 開發區：沙盒的錯誤訊息是否說清楚缺什麼；積木代數用範本做一次靜態驗證 | partial | Red banner: 'the sandbox needs the opencode CLI, which was not found ([WinError 2] 系統找不到指定的檔案。). Install it (npm i -g opencode-ai) or set CELLGEN_OPENCODE_BIN.' It says what is missing and how to fix it (English, matches |
| U11 | 訓練與評估：看懂評估表、匯出一份 SFT JSONL | pass | 測試集（5 題，不進訓練）：AOI21_X1、OAI22_X1、NOR4_X1、AND3_X1、XOR2_X1 and 4 variant rows each with 跑. History table (all '8 小時前', done): llm_both 100% / 6.60 steps / 0%, llm_explicit 100% / 7 / 0%, llm_pure 100% / 3.60 / 0%, scripted  |
| U12 | 平板寬度（768px）下各頁是否還能用 | partial | Workbench stacks into one column (form, in-progress list, result card, layout, then actions and steps) and is usable, but the 4-tab panel (大腦建議 / Agent 對話 / 目前模型 / 引擎出圖) collapses to a clipped strip (container about 5 px |

問題清單（依嚴重度）：

| 情境 | 類別 | 嚴重度 | 問題 |
|---|---|---|---|
| U04 | 指南 §7.4 接手 | blocker | Guide says: stop the agent, then keep operating by hand, and the episode will end as 人接手. In the UI pressing 停止 agent closes the episode as abandoned ('stopped by user') and the action form disappears, so you cannot continue by hand and I saw no 接手/take-over button and no 人接手 outcome. |
| U05 | 指南 §7.4 | blocker | Guide describes a 推翻這步 button on agent steps and a take-over flow; neither can be found in the UI. Also §10.2 and §12 rely on it. |
| U05 | 介面 | blocker | The 推翻這步 / 接手 controls are missing from the workbench, so human-override preference data (DPO) cannot be created from the UI. |
| U12 | 介面 | blocker | At 768 px the workbench bottom tab panel (大腦建議 / Agent 對話 / 目前模型 / 引擎出圖) is squashed to ~5 px: only a clipped row of tab names is visible and the agent dialogue and model config cannot be read. |
| U02 | 指南 §7.1 | confusing | Guide lists a 機密設計 checkbox in the new-episode form; the form at 1440x900 has no such field (preset, netlist, cell, task, time limit only). |
| U03 | 指南 §12 / §15 | confusing | The guide only covers 'route_with_placement INFEASIBLE' and 'big cell too slow'. It does not say what to do when plain solve_full is INFEASIBLE on the first try, or that some cells in a process (like AOI21_X1 on FinFET_3T_SH) are simply unroutable and the right outcome is 放棄. I had to guess when to stop. |
| U03 | 指南 §7.2 | confusing | Guide says 最佳 objective is 'the best score'; it does not say that an unrouted placement-only result counts. With only an unrouted, verifier-failing result the card still shows 最佳 4,997. |
| U10 | 指南 §5.2 | confusing | Guide does not say that the template is already loaded at start, that a template identical to an existing block shows '已有同義積木' and cannot be saved, or what the greyed save button means. |
| U03 | 介面 | confusing | The layout panel says '還沒有解。先執行 solve_full' after solve_full has already been run and returned INFEASIBLE; it should say the last solve was infeasible. |
| U03 | 介面 | confusing | 最佳 objective keeps the unrouted placement-only score (4,997) while 獨立驗證 is 未通過, which reads as a good result. |
| U04 | 介面 | confusing | The agent relaxed a rule at step 2 and every later solve fails verification, but the workbench only shows 未通過; nothing explains that rules_intact is the cause. |
| U07 | 介面 | confusing | Search results are not clickable (no link to the playbook entry, rule or wiki page) and the snippet is cut mid-word. |
| U10 | 介面 | confusing | Sandbox shows a permanent '正在準備工作區…' spinner text under the error banner, so it looks like it is still loading; the banner is English only and sits above the pane. |
| U01 | 指南 §4 | minor | Guide says the first two tabs are the original Studio and the last four are the platform; the UI draws a divider but gives no label, which is fine. Nothing wrong, only noting the guide does not list the sub-routes (#/training, #/knowledge, ...). #/train is not a valid route and falls back to 開發區. |
| U02 | 指南 §7.2 | minor | Guide says the stats row has five numbers; the UI also shows 線長 and 翻轉 N 顆 (and a status sub-label such as OPTIMAL / 第 N 步). 翻轉 and 線長 are not explained. |
| U02 | 指南 §7.4 | minor | Guide says the buttons are 人工確認完成 / 人工放棄; the UI buttons are labelled just 完成 and 放棄 (the finish summary text is 人工確認完成). |
| U02 | 指南 §7.1 | minor | Preset FinFET_3T_SH is not listed in the guide (known). |
| U03 | 指南 §7.3 | minor | Guide says the 'unfix_instances' button for names=[] is 套用 and does not solve; matches. But it does not tell how to type names=[] (field is left empty = all); the placeholder says 'empty = all', which is enough. |
| U04 | 指南 §7.1 | minor | Guide does not say a local agent run takes ~3 min and ends by itself at 12 steps with outcome abandoned; it also does not mention that an agent can relax a rule and leave the whole episode unverified. |
| U06 | 指南 §8 | minor | Guide says the task column appears when the window is wide enough; at 1440x900 it is not shown. |
| U06 | 指南 §8 | minor | Guide does not say replay time (~20 s here) is shown only as the label '重播中…' without progress. |
| U07 | 指南 §9 | minor | Guide says search covers rules, blocks, wiki and playbook; the 'dummy' search returned only playbook entries and no result type tells me whether rules/wiki were truncated by a 10-hit cap. |
| U08 | 指南 §6.2 | minor | Guide does not say that the form is pre-filled with a default JSON of 5 sets and default cell AOI21_X1; the guide's example JSON has 4 sets with different values. |
| U09 | 指南 §6.3 / §13 | minor | Guide says to tick 機密 for customer designs; the checkbox is already ticked by default in the UI, and §11.1 says the API default is confidential. Not stated for the UI. |
| U09 | 指南 §6.3 | minor | Guide says nothing about the generated episode using a 120 s time limit instead of the usual 60 s. |
| U10 | 指南 §5.2 | minor | Guide says 50 built-in rules (9+20+16+5); the header says 規則數量 36 (= 20+16, excludes skeleton/non-constraint) without explanation. |
| U10 | 指南 §15 | minor | Guide row for the opencode error matches, but does not say the pane will keep reading '正在準備工作區…' forever. |
| U11 | 指南 §10.1 | minor | Guide says all four variants score the same; true (all 100%) but step counts differ (3.6 to 7) and the guide does not explain how to read 每步平均改善 0%. |
| U11 | 指南 §10.3 | minor | Guide says exports are listed 'below' and downloadable; the export shows the file path and a size link; there is no row count for confidential exclusions (my confidential UI_INV episode is not counted, which is right). |
| U12 | 指南 §4 | minor | Guide promises side-by-side layouts become stacked at tablet width; true, but it says nothing about the workbench's brain/dialog tabs. |
| U01 | 介面 | minor | When the page is reached by changing the URL hash (paste link / navigate), the content switches but the highlighted top tab does not follow (e.g. on Episodes the 'Agent 工作台' tab stays highlighted; on #/experiment 訓練與評估 was highlighted). Guide §4 promises that pasted URLs work. |
| U01 | 介面 | minor | An unknown hash such as #/train silently shows 開發區 instead of any 'page not found'. |
| U02 | 介面 | minor | Left-hand form keeps showing the previous selection and does not reflect the episode that is open (e.g. after opening a netlist episode the cell dropdown still reads NAND2_X1). |
| U02 | 介面 | minor | Screenshots taken right after clicking sometimes show the previous state (the UI updates a second or two later); the finish and solve results appear late without a spinner I could see. |
| U03 | 介面 | minor | The step list shows only '—' and 驗證 未通過 for an INFEASIBLE solve; the word INFEASIBLE appears only in the top card sub-label and in the 大腦建議 text ('Last solve: INFEASIBLE'). The first infeasible step has no tag; only later ones get 失去可行性. |
| U03 | 介面 | minor | Verifier failure reason (which check failed, e.g. 'routed' or solver status) is not shown on the workbench card; only the red 未通過. |
| U04 | 介面 | minor | Agent 對話 tab is a long raw dump of the prompt (English); no collapsing or per-turn summary. |
| U06 | 介面 | minor | Operator and status filter dropdowns show raw English values (human, cloud_model, local_model, open, success, unverified, abandoned) while the table shows 人 / 地端 agent / 成功 / 放棄. |
| U06 | 介面 | minor | No visible confirmation after pressing 標註 (the text stays in the box; only the line above updates). |
| U07 | 介面 | minor | Playbook count rose from 42 to 43 during the session (header of 訓練 page says 43), fine, but the playbook pane header '(42)' vs training page '全部 43' differ momentarily. |
| U08 | 介面 | minor | No progress indicator while the sweep runs; the results table just fills in. Start button greys out. |
| U08 | 介面 | minor | After navigating away and back, the results remain but the form resets to AOI21_X1, so results (NAND2_X1) and form disagree. |
| U08 | 介面 | minor | Opening the sweep episode in the workbench briefly showed 0 steps / 尚未求解 before the 13 steps loaded. |
| U09 | 介面 | minor | Netlist textarea has an example in its placeholder; the cell/preset on the left of the workbench stays on the previous selection (NAND2_X1) while the open episode is UI_INV. |
| U10 | 介面 | minor | Header chips 'connecting / workspace' stay amber with no explanation. |
| U11 | 介面 | minor | Stat '已驗證策略 0 · 全部 43' and playbook page count differ by one while episodes are being created, no refresh indicator. |
| U11 | 介面 | minor | 排序正確率 shows '—' with MAE 0 at 60 samples; no hint why. |
| U12 | 介面 | minor | Top navigation highlight does not follow the page after URL navigation (also seen at desktop). |
| U12 | 介面 | minor | 實驗區 batch-run page keeps the narrow left form with a large empty right pane at tablet width. |

UI 測試建立的 episodes：`ep_f61a72c08e`, `ep_bb1ebf1cd3`, `ep_85e24c9747`, `ep_a9f4dca40e`, `ep_12ae942f0b`, `ep_408c9d2608`, `ep_5dd1ff6166`

### 5. 怎麼重跑與擴充

```powershell
.venv\Scripts\python.exe -X utf8 -m cellgen_platform.suite run --run-id <新的 id>
```

* 只跑部分：`--only SC03,SC10`；含探索、訓練、評估：`--full`。
* 加 cell 或參數：在 `catalog.json` 對應情境的 `cases` 加一筆；加新種類：在 `suite.py` 寫一個 `k_<kind>`。
* 重新產生報告（例如 UI 結果後來才補上）：`python -m cellgen_platform.suite report --run-id <id>`。
* 這次 run 的 episode 都帶 `suite:<run_id>` 標籤，預設在測試集，不會進 playbook、案例與訓練資料。

