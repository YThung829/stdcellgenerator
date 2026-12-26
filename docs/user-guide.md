# CellGenerator Studio 使用者指南

適用版本：分支 `claude/agent-native-platform`（2026-12-26）
第一次用？先看 [README](../README.md)，再把 [examples/try-me](../examples/try-me/) 的檔案丟進第 1 站。這份是給想深入的人。
系統架構圖（含各模組完成度與待辦）：[platform-architecture.svg](platform-architecture.svg)
設計理由與情境：[platform-system-analysis.md](platform-system-analysis.md)　啟動細節：[platform-runbook.md](platform-runbook.md)

這份指南寫給**要用這個平台做事的人**：工程師、做實驗的人、要訓練地端模型的人。
它從「平台是什麼」講起，接著一頁一頁走過介面，最後是常見工作的做法和疑難排解。

---

## 目錄

1. [平台在做什麼](#1-平台在做什麼)
2. [先懂這八個詞](#2-先懂這八個詞)
3. [安裝與啟動](#3-安裝與啟動)
4. [介面總覽](#4-介面總覽)
5. [開發區](#5-開發區)
6. [實驗區](#6-實驗區)
7. [Agent 工作台](#7-agent-工作台)
8. [Episodes](#8-episodes)
9. [知識庫（顯式大腦）](#9-知識庫顯式大腦)
10. [訓練與評估（隱式大腦與 RL 迴圈）](#10-訓練與評估隱式大腦與-rl-迴圈)
11. [讓雲端模型當老師（MCP）](#11-讓雲端模型當老師mcp)
    * [直接打 HTTP API](#111-直接打-http-api)
12. [常見工作的做法](#12-常見工作的做法)
13. [機密設計與資料](#13-機密設計與資料)
14. [設定（環境變數）](#14-設定環境變數)
15. [疑難排解](#15-疑難排解)
16. [已知限制](#16-已知限制)

---

## 1. 平台在做什麼

CellGenerator 用 CP-SAT（SMTCellUCSD 2.0 引擎）同時解 standard cell 的擺放與繞線。
這個平台把「怎麼把一顆 cell 解好」變成**可以被記錄、被學習的操作序列**：

* 人、雲端模型、地端模型（Ollama 上的 qwen3:8b）、自動探索程式，都透過**同一組動作（action）**操作引擎。
* 每一步都存進 episode 資料庫：做了什麼、為什麼、結果如何、有沒有通過獨立驗證。
* 這些資料餵給兩個「大腦」：
  * **顯式大腦**：規則、策略手冊（playbook）、wiki、案例。人看得懂，也能改。
  * **隱式大腦**：動作效果預測器，以及拿去微調模型的 SFT／DPO 資料集。
* 大腦再回頭影響下一次的決策。這就是 RL 迴圈的四個支柱：**資料收集器、顯式大腦、隱式大腦、RL 迴圈**。

最終目標是：地端模型學會像專家一樣，先挑一個好繞的擺放，再繞線，用更少的求解時間拿到通過驗證、成本更低的版圖。

## 2. 先懂這八個詞

| 詞 | 意思 |
|---|---|
| **Episode** | 一次解題的完整紀錄：初始設定、每一步動作、每一步結果、對話、最後的結局（成功／放棄／未通過驗證／人接手）。 |
| **Action（動作）** | 對求解設定的一次操作，例如 `solve_full`、`fix_instances`、`set_objective_weights`。全部 22 個，見 [§7.3](#73-動作清單)。所有操作者都只能用這些動作。 |
| **ModelConfig（模型設定）** | 引擎每次求解都是重新建模，所以「目前的模型」其實是一份設定：preset、cell、成本權重、停用的規則、掛上的積木、釘住的電晶體位置。每個動作都是對這份設定的修改。 |
| **Objective 與 Score** | Objective 是 solver 自己回報的成本，會被權重旋鈕改變（把 `via_cost` 設成 0，objective 就「變好」）。**Score** 是把同一份版面用架構的參考成本重新計價，旋鈕改不動它。平台的「最佳分數」、評估、獎勵一律看 score。**注意 API 的欄位名稱**：結果裡的 `objective` 就是 score，solver 自己的數字叫 `solver_objective`。 |
| **驗證器（Verifier）** | 獨立於 solver 的檢查：solver 狀態、規則沒有被偷偷關掉（`rules_intact`，用 `relax_rule` 或用 `set_solver_option` 放寬規則都算）、結構（越界、層數、同一段線兩個 net）、邏輯 LVS（`lvs`：從版面幾何重建連線，和 netlist 比對開路與短路；支援 FinFET、CFET、QFET）、DRC（需要 deck）。**通過驗證**才算一個可用的結果。只解擺放（`solve_placement_only`）的結果一定「未通過」，因為還沒繞線（`routed` 檢查），這是正常的，也不算模型缺口。 |
| **操作者（Operator）** | 誰做的這一步：`human`（人）、`cloud_model`（雲端老師）、`local_model`（地端 agent）、`auto_explore`（自動探索）、`replay`（重播）。 |
| **積木（Block）** | 掛到引擎上的額外 constraint。有兩種：開發區沙盒裡用 Python 寫的 plugin，以及用「積木代數」寫成 JSON 的代數積木。 |
| **測試集（split = test）** | 被保留下來做評估的 episode／任務。它們不會進 playbook、案例庫，也不會進訓練資料，避免 agent 先看到考題。 |

## 3. 安裝與啟動

### 3.1 一次性安裝（Windows PowerShell）

最簡單：一行裝好並啟動。

```powershell
.\scripts\start.ps1 -Install
```

想自己一步一步裝：

```powershell
uv venv --python 3.11 .venv
```

```powershell
uv pip install --python .venv\Scripts\python.exe -e "engine[dev,mcp]" -e "services/api[dev]" -e services/worker -e "services/platform[dev,mcp,analytics]"
```

```powershell
npm --prefix apps/web install
```

* 引擎需要 Python 3.11 以上，所以用專案自己的 venv。
* 字型以 npm 套件打包，內網離線也能用。
* 開發區的沙盒另外需要 opencode CLI：`npm i -g opencode-ai`（或設 `CELLGEN_OPENCODE_BIN`）。沒裝也能用平台的其他部分。

### 3.2 啟動

```powershell
.\scripts\start.ps1
```

腳本會等平台就緒，再自動打開 <http://localhost:5180>。它會起兩個程序：API（port 8000）和前端（port 5180）。
停止：`.\scripts\stop.ps1`。它只停 `start.ps1` 開的程式。

> 自己手動起 API 時，**一定要加 `-X utf8`**。中文 Windows 的預設編碼是 cp950，引擎輸出會解碼失敗。

### 3.3 地端模型（選用）

要讓地端 agent 動起來，需要 Ollama 在 `http://localhost:11434` 執行，並且裝好模型：

```powershell
ollama pull qwen3:8b
```

平台會用 16k token 的 context 呼叫它（約 6 GB VRAM）。工作台左下角會顯示「Ollama 可連線 · qwen3:8b」或「Ollama 連不上」。
沒有 Ollama 時，人工操作、腳本策略、自動探索都照常可用。

## 4. 介面總覽

打開網頁，先看到「從這裡開始」和 6 個站：放電路、選製程、開始排版、看結果、拿檔案、教系統。
一站只做一件事，照順序走就好。

想做更多，再用下面的進階頁。前兩個是原本的 Studio，後面是平台：

| 分頁 | 一句話 | 主要使用者 |
|---|---|---|
| **開發區** | 和 agent 討論製程、寫積木（沙盒），或用代數組積木並證明等價 | 製程／規則工程師 |
| **實驗區** | 批次跑 artifact、固定擺放掃繞線參數、從 SPICE netlist 產生版面 | 做實驗的人 |
| **Agent 工作台** | 開一個 episode，自己一步步操作，或交給地端 agent | 所有人 |
| **Episodes** | 所有軌跡，重播比對、事後標註、劃分測試集 | 資料與評估 |
| **知識庫** | 檢索規則、playbook、wiki、案例、模型缺口 | 所有人 |
| **訓練與評估** | 評估地端模型、訓練預測器、匯出資料集、自動探索 | 訓練模型的人 |

介面會跟著系統的淺色／深色模式切換。視窗窄時（平板寬度），左右並排的版面會改成上下排列。

網址會記住你在哪一頁，例如 `#/workbench/ep_f64fc7b26e` 重新整理後仍然打開同一個 episode，可以直接貼給同事。

## 5. 開發區

開發區上方有兩個子頁。

### 5.1 沙盒（和 agent 討論、寫 Python 積木）

左邊是 opencode（一個 coding agent）的工作區，右邊是側欄。

1. 進入開發區時，平台會自動準備一份可拋棄的引擎副本並啟動 opencode，最近一次的快照會還原回來（標題列顯示「已還原 N 段對話」）。
2. 用自然語言請 agent 寫 constraint plugin，例如「CFET 的 MIV 不能放在 cell 左右邊界那一欄」。agent 會照 `AGENTS.md` 的介面產生檔案，右側「Plugins」會列出來。
3. 按「跑 smoke」：用目前的 plugin 解一顆 INV_X1，確認引擎還解得動，並顯示 objective。
4. 在「匯出」輸入名稱後按「匯出」，就成為一個 **artifact**。這是把成果帶出沙盒的唯一路徑。匯出的積木會自動出現在知識庫的「規則與積木」，任何 episode 都能用 `add_block` 掛上。

標題列右邊的「暫停／恢復／重建」只在開發區出現：

* **暫停**：先存快照再停，可以放心離開。
* **恢復**：從快照接回。
* **重建**：丟掉沙盒重新來過。

### 5.2 積木代數（組合、驗證、證明）

積木代數讓你**用資料而不是程式碼**描述 constraint。agent 也只能用這種方式產生新規則，所以它能產生的規則空間有限、而且可以驗證。

畫面分三欄：

* **左：覆蓋率地圖。** 引擎的 50 條 built-in 規則依分類列出：
  * 模型骨架（9 條）：定義什麼是擺放、繞線，不進代數。
  * 可組合（20 條）：用現有代數組得出來。
  * 需補積木（16 條）：缺 primitive。
  * 非 constraint（5 條）：建變數、調界。

  每條旁邊顯示證明狀態。點一條規則，就把它設為「要取代／證明的對象」。
* **中：積木編輯器。**
  * 寫 spec（schema `smtcell/constraint-algebra@1`），或從「範本」開始。
  * 下方即時顯示靜態驗證、canonical form，以及是否和現有積木同義。同義的話不會另存一份。
  * 「存進積木庫」會寫到 `data/platform/blocks/algebra/<id>.json`。
* **中下：證明等價。** 選積木和要取代的 built-in，選測試 cells，按「開始證明」。每個 cell 解三次：預設、關掉規則（對照）、換成積木。結論有三種：

  | 結論 | 意思 |
  |---|---|
  | **已證明等價** | 每個 cell 換成積木後都等於預設 |
  | **測不出差異** | 換成積木等於預設，但關掉規則也等於預設。這批 cell 分不出有沒有這條規則，要換更難的 cell 再證 |
  | **結果不同** | 至少一個 cell 不一樣，積木和原規則不等價 |

* **右：代數積木庫與補積木佇列。** 佇列把兩個數字並排：這個 primitive 擋住幾條 built-in（紙上需求），以及 agent 和人實際要求過幾次（實際需求）。決定下一個 primitive 先做誰，就看這張表。

> 只有「已證明等價」的積木可以合法取代 built-in。用 `relax_rule` 關掉規則、又沒有等價積木頂上時，驗證器的 `rules_intact` 會判為未通過，這樣才不會用違規版面換分數。

## 6. 實驗區

### 6.1 批次實驗（artifact × cells）

原本 Studio 的功能：挑一個 artifact 和一批 cell，各自求解，比較 objective 和耗時，也能看每個 run 的 log 和出圖。

### 6.2 繞線參數掃描（固定 placement）

回答「同一個擺放，換不同繞線參數會怎樣」。

1. 選 preset 和 cell。
2. 在「參數組合」填一個 JSON 陣列，每一項是一組參數。可以用成本權重（`metal_cost`、`via_cost`、`virtual_edge_cost`），也可以用 solver option（`limit_m2_usage`、`insert_num_db`、`enable_via_induce` 等）：
   ```json
   [
     {"via_cost": 2},
     {"via_cost": 10},
     {"metal_cost": 2, "via_cost": 8},
     {"limit_m2_usage": true}
   ]
   ```
3. 按「開始掃描」。平台先解一次當基準，再把擺放固定住，對每一組參數只重新繞線。每組只帶它寫到的權重，其他權重回到架構原本的值。
4. 結果表列出每組的狀態、objective、via 數、線長、耗時、驗證。點一列可以看那一組的版面，也能「在工作台開啟」這個 episode。

整個掃描是一個 episode，每一組參數是一個 action，所以結果也會成為預測器的訓練樣本。

### 6.3 Netlist → Layout

1. 貼上電晶體層級的 SPICE／CDL `.SUBCKT`，取個名稱。
2. 客戶設計請勾「機密（客戶設計）」，規則見 [§13](#13-機密設計與資料)。
3. 按「儲存 netlist」，選 preset 後一鍵生成版面。平台會開一個 episode 並在工作台打開。

之後在工作台開新 episode 時，「Netlist」下拉也能選到這份上傳的 netlist。

## 7. Agent 工作台

平台的核心頁。畫面分三欄：左邊開 episode，中間看結果，右邊操作和看步驟。

### 7.1 開一個 episode

左欄「新的 episode」：

| 欄位 | 說明 |
|---|---|
| 製程 preset | `FinFET_4T_SH`、`CFET_4T_SH`、`QFET_4T_SH`，以及資源較少的難題製程：`FinFET_3T_SH`（M0 每排少一條）、`FinFET_4T_SH_M1C3`（每三條 M1 關一條）、`FinFET_3T_SH_M1C3`（兩者都砍）。製程就是這個 episode 的資源預算，開了之後不能換 |
| Netlist | 「preset 內建元件庫」，或你在實驗區上傳的 netlist |
| Cell | 這份 netlist 裡的 subckt，例如 `NAND2_X1 · 4T 4N` |
| 任務 | 給 agent 的話，也是事後標註的起點。預設「把線長和 via 數壓低，最後要通過驗證。」 |
| 每次求解時間上限（秒） | 預設 60 |
| 機密設計 | 勾選後雲端模型不能碰、不進匯出 |

然後選誰來做：

* **我自己操作**：開 episode，你在右欄一步步下動作。
* **交給地端 agent**：qwen3:8b 自己讀知識、查狀態、下動作，直到改善停止或達步數上限，最後 `finish`。如果 agent 用完步數還沒自己收尾，途中有驗證通過的版面就以其中最好的記為成功，一個都沒有才記為放棄。
* **腳本策略**：不用 LLM 的基準策略，依預測器排序嘗試動作。評估時拿來當對照組。

左欄下方「進行中」列出還沒結束的 episode。

### 7.2 看結果（中欄）

* **頂部**：cell 名稱、狀態、操作者、episode id、任務。下面一排數字：

  | 數字 | 意思 |
  |---|---|
  | 最佳 objective | 目前最好的分數，以 score 計 |
  | 最新 objective | 最近一次求解的結果 |
  | via 數 | 最近一次求解用到的 via |
  | cell 寬度 | 最近一次求解的 cell 寬度 |
  | 獨立驗證 | 通過或未通過；沒有 DRC deck 時會註明「DRC deck 未設定」 |

* **目前版面**：擺放與繞線圖。顏色和版圖工具一致：M0 琥珀、M1 青、M2 洋紅、diffusion 綠、gate 紅。右側圖例列出 nets，滑鼠移到 net 名稱（或線段）上會只強調那一條。在右欄點某一步，就會顯示那一步的版面；按「回到最新」回來。
* **下方四個分頁**：

  | 分頁 | 內容 |
  |---|---|
  | 大腦建議 | 左邊是「地端 agent 這一輪會讀到的內容」：狀態摘要、相關 playbook、相似案例。右邊是「隱式大腦：候選動作排序」，列出每個動作的預期 Δ 和 P(可行)。資料不足時顯示「?」，來源欄位會說明是模型還是經驗平均。如果每一列都是 `-0.0%`、P(可行) 空白，表示預測器還沒學到這個狀態的任何差異，當作沒有建議即可 |
  | Agent 對話 | 地端 agent 的完整對話與 tool call。人或腳本操作的 episode 沒有對話 |
  | 目前模型 | 現在的 ModelConfig：權重、停用規則、積木、釘住的電晶體 |
  | 引擎出圖 | 引擎自己畫的 PNG |

### 7.3 動作清單

右欄上方「操作（與 agent 用同一組 action）」。選動作、填參數：不求解的動作按「套用」，會求解的按「執行並求解」。

| 類別 | 動作 | 會求解 | 做什麼 |
|---|---|---|---|
| 設定 | `load_cell` | | 換 cell／preset／netlist，並清掉釘住的位置 |
| 求解 | `solve_full` | ✓ | 擺放與繞線一起解。釘住的電晶體會保持釘住 |
| | `solve_placement_only` | ✓ | 只解擺放，保留擺放本身的合法性規則（gate sharing、gate-cut window、LISD sharing）。大 cell 快很多。結果沒有繞線，所以驗證一定「未通過」（`routed` 檢查），下一步接 `route_with_placement` |
| | `route_with_placement` | ✓ | 把目前解的擺放全部釘住，只重新繞線。**釘住會一直保留**，之後的 `solve_full` 也照樣釘著；要自由重解，先 `unfix_instances names=[]` |
| | `resolve_window` | ✓ | 視窗外釘住、視窗內放開重解（擺放層級的 LNS） |
| 調模型 | `set_hint` | | 給電晶體建議位置 |
| | `fix_instances` | | 釘住指定電晶體 |
| | `unfix_instances` | | 放開指定電晶體；`names=[]` 全部放開。名稱錯了會報錯並列出目前釘住的 |
| | `enable_mirror` | | 指定電晶體翻轉 |
| | `enable_dummy_slots` | | 允許的 diffusion break 數（dummy） |
| | `set_objective_weights` | | 參數 `metal_cost`、`via_cost`、`virtual_edge_cost`（整數 0–100）。沒寫到的權重維持原值；`null` 也是「不動」，不是還原。要讓沒寫到的權重回到架構預設，加 `reset_others: true`。只影響 `solver_objective`，不影響 score |
| | `set_solver_option` | | 白名單內的 solver 旗標 |
| 規則與積木 | `relax_rule` / `restore_rule` | | 停用／恢復 built-in 規則 |
| | `add_block` / `remove_block` | | 掛上／拿掉積木 |
| | `compose_block` | | 用代數 spec 組新積木並掛上，可指定取代哪條 built-in |
| 查詢 | `query_state` | | 目前狀態摘要 |
| | `query_knowledge` | | 查規則、playbook、wiki、案例 |
| | `run_verifier` | | 對目前結果重跑驗證 |
| | `predict_effects` | | 預測器對候選動作的預估 |
| Episode | `finish` | | 結束 episode：`outcome` 是 `success` 或 `abandoned`，加一句 `summary`。和工作台的「人工確認完成／人工放棄」效果相同 |

設定類動作不求解，所以可以先調好幾個旋鈕，再解一次。求解是唯一昂貴的步驟。

### 7.4 步驟時間軸（右欄下方）

每一步顯示操作者、動作、參數、結果（score 與相對上一步的 Δ）、驗證、耗時。不同的情況會加上標記：

* **前置條件不符**：例如還沒解就要 `route_with_placement`。
* **失去可行性**：這一步讓問題變成不可行。
* **人推翻**：這一步是人推翻 agent 後的替代動作。

**推翻 agent。** 地端 agent 做的每一步下方都有「推翻這步」按鈕（agent 執行中時先停止它）。按下後會開一個對話框：

1. 寫下為什麼這步不對。這段話會成為偏好資料的說明，必填。
2. 選填「應該做什麼」：挑一個動作並填參數（JSON）。
3. 按「記錄推翻」。

平台會記一筆 override，這是 DPO 最有價值的「被拒／被選」資料。episode 還開著時，你選的替代動作會立刻執行；episode 已經結束（例如 agent 跑完自己收尾了）時，只記成偏好資料，不會執行。所以 agent 跑完之後回頭審它的步驟也有用。

**接手。** agent 執行中時手動操作會暫停。按「停止 agent，由我接手」：agent 在這一輪結束後停下，episode 保持開啟，操作表單回來，從同一個狀態繼續。之後你按「完成」且驗證通過，結局會記為「人接手」（不是 agent 的成功）；按「放棄」則記為放棄。

背景工作（探索、評估）裡的 agent 被停止時沒有人接手，那些 episode 仍會直接記為放棄。

**結束 episode。** 按「人工確認完成」或「人工放棄」。結束時平台會自動：

1. 以最佳的「通過驗證」結果作為這個 episode 的成果。
2. 跑反思：比對每一步的 Δ，新增或累計 playbook 條目，存成案例。
3. 如果是測試集 episode，就跳過知識更新。

## 8. Episodes

左邊是所有 episode 的表格，可以依操作者、狀態篩選。欄位有 cell、操作者、狀態、步數、最佳分數、資料集（訓練／測試）、時間。窗夠寬時會多顯示任務欄。

點一列，右邊顯示詳情：

* **完整軌跡**：和工作台的時間軸相同。
* **事後標註目標（hindsight relabeling）**：在「實際達成了什麼？」寫下這個 episode 真正做到的事，按「標註」。失敗的 episode 也能因此變成「達成另一個目標」的成功範例。
* **重播並比對**：用初始設定重新套用每一個動作並求解，逐步比對 status 與 objective。

  > 引擎在同一設定下不保證版面幾何相同，只保證指標相同，所以重播只比指標。

  結果會顯示「每一步都重現了」或「有步驟沒有重現：…」。重播會另開一個 episode（操作者 `replay`），所以 Episodes 清單會多一筆；耗時約等於原本所有求解的時間加總。查詢類步驟不會重播。
* **設為測試集（不進訓練）／移回訓練集。**
* **在工作台開啟**：回到工作台繼續看或操作。

## 9. 知識庫（顯式大腦）

規則是法律；playbook 是從成功與失敗中數出來的策略；每一條都連回產生它的 episode。

右上角「知識體檢（lint）」會從 episode 資料庫重算每條策略的計數，對不上的標成過期，engine 版本變了的標成待驗證。

| 子頁 | 用途 |
|---|---|
| **檢索** | 一個搜尋框同時查規則、積木、wiki 頁、playbook 條目。agent 用的是同一個查詢（`query_knowledge`）。關鍵字至少三個字元。 |
| **Playbook** | 策略條目：動作與條件、有效／有害／無效次數、狀態。點一條看證據（最近 20 筆 episode），也可以改寫建議，或手動設為候選／已驗證／避免／停用。計數由系統維護，人不能改。有效次數達門檻（預設 3）才會從「候選」升為「已驗證」，只有已驗證的會進入 agent 的 context。 |
| **洞見（Playbook 裡標「洞見」）** | 反思器整理出的文字教訓，例如「中型 cell 有熱點時，先改擺放再調 via 成本」。產生方式見下方 9.1。新洞見一律從「候選」開始，agent 會看到它標成 UNPROVEN；之後 agent 用了它、而且驗證器認可結果，才會累積有效次數並升級。 |
| **規則與積木** | 引擎 built-in、沙盒匯出的 artifact、代數積木，每條一頁：做什麼、掛在哪個階段、哪些 episode 停用過、停用後結果如何。 |
| **Wiki** | markdown 頁，人可以編輯。頁面裡標成 auto 的區塊由系統重算，儲存時會保留系統版本；其他內容歸你。 |
| **案例** | 每個結束的 episode 存成一筆：狀態向量、做了什麼、改善多少。agent 依相似度取用。 |
| **模型缺口** | 驗證器抓到、但 CP-SAT 模型沒擋住的違規。有缺口時，帶著它回開發區補一個積木。 |

### 9.1 反思與整理（ACE 流程）

顯式大腦照 ACE（Agentic Context Engineering，ICLR 2026）的做法更新，分四步：

1. **產生者**：操作 episode 的人或 agent。agent 的簡報裡每條策略都帶編號（`[pb-0007]`、`[in-0003]`），系統從對話記錄知道它看過哪幾條。
2. **反思器**（地端模型）：讀整個 episode 的步驟、分數、驗證結果，寫出錯在哪、根因、正確做法、一條可重用的教訓，並把看過的每條策略標成有幫助、有害或無關。可以自己再修一輪（預設 2 輪，`CELLGEN_REFLECTOR_ROUNDS`）。
3. **整理器**（地端模型）：把教訓變成增量操作。只允許「新增一條洞見」，不准改寫既有條目；條件只能從固定的狀態詞彙裡挑。
4. **合併**（純程式，不用模型）：檢查格式；同條件下內容和既有洞見太像（字元三連字相似度 ≥ 0.8）就併進舊的，不新增；標記換成計數。

兩道防線避免模型的意見蓋過事實：

* 模型說「有幫助」，只有在那個 episode 真的有驗證通過的結果時才算數；被擋下的標記記在 `playbook_log`。
* 新洞見從「候選」開始，要靠真實 episode 的計數才會升級。

洞見超過 150 條時會自動精簡：合併近似重複、停用沒有任何有效紀錄的舊候選。手動觸發：

```powershell
Invoke-RestMethod -Method Post http://localhost:8000/api/platform/knowledge/refine
```

離線多輪反思（對所有已結束的 train episode 跑；同一個 episode 的標記只在第一次反思時計數，之後幾輪只會新增或合併洞見）：

```powershell
Invoke-RestMethod -Method Post http://localhost:8000/api/platform/knowledge/reflect -ContentType application/json -Body '{"epochs": 2}'
```

反思器預設關閉，啟動 API 前設 `CELLGEN_LLM_REFLECTOR=1` 才會跑。qwen3:8b 每個 episode 約 30 秒。測試集（test split）的 episode 不會被反思，免得大腦背到考卷。

## 10. 訓練與評估（隱式大腦與 RL 迴圈）

這一頁由上往下的順序，就是「先看結果、再看資料、再看怎麼變強」。

### 10.1 固定測試集評估：地端模型有沒有變成專家

左邊是測試集（目前 5 顆：AOI21、OAI22、NOR4、AND3、XOR2，都不進訓練）和四個變體，各有一個「跑」按鈕：

| 變體 | 意思 |
|---|---|
| `scripted` | 不用 LLM 的基準策略 |
| `llm_pure` | 只有地端 LLM，沒有大腦（連查知識的工具都拿掉） |
| `llm_explicit` | LLM ＋ 顯式大腦 |
| `llm_both` | LLM ＋ 顯式 ＋ 隱式大腦 |

建議順序：先跑 `scripted` 當基準，再依序跑 `llm_pure` → `llm_explicit` → `llm_both`。

右邊的歷史表列出每次評估的驗證通過率、平均步數、每步平均改善。被中止或作廢的評估會變淡並標「作廢」。

> 目前這 5 顆在 60 秒內第一步就能證到最佳解，所以四個變體分數相同，分不出好壞。要分出高下，測試集得換成 LHQ、DFFHQN、XOR2AOI22 這類大 cell（見架構圖的待辦）。

### 10.2 資料統計

這一排數字回答「資料夠不夠」：

* episodes（依操作者分）、自動探索、求解步數、對話訊息
* 人推翻 agent 的次數（最有價值的偏好資料）
* 已驗證策略
* 模型缺口

### 10.3 三層學習

| 層 | 在做什麼 | 你可以做的事 |
|---|---|---|
| **Context 層**（運作中） | 每個 episode 結束就增量更新 playbook 與案例，不動權重。下一個 agent 立刻讀得到 | **自動探索**：填要擾動的 cells 和 episode 數，按「開始探索」。它會縮時限、關 dummy、改成本權重，用高 ε 策略系統性嘗試動作組合，失敗也收。這是冷啟動資料的來源 |
| **推薦層**（依資料量） | 動作效果預測器排序候選動作。agent 以 ε 機率（預設 0.1）刻意嘗試非最佳動作 | **訓練新版本**：樣本超過 30 筆就能訓練，顯示版本、樣本數、排序正確率。新版本立即生效 |
| **權重層**（匯出就緒） | 把資料變成可以微調模型的格式。訓練要在 Linux＋GPU 上做 | **蒸餾資料集**：匯出 SFT JSONL（驗證通過的成功軌跡）、DPO JSONL（推翻＋同狀態成敗對）、Agent Lightning 任務、Parquet（給 DuckDB 分析）。匯出的檔案列在下方可以下載 |

微調與 RL 的完整流程見 [platform-runbook.md §5](platform-runbook.md)。簡單說：

1. 匯出 SFT／DPO。
2. 在 GPU 機器上用 TRL／Unsloth 微調 Qwen3-8B。
3. 轉 GGUF，用 `ollama create` 建新模型。
4. 設 `CELLGEN_AGENT_MODEL` 換上新模型。
5. 回到 10.1 跑評估，有進步才上線。

### 10.4 背景工作

探索、評估、掃描、證明都是背景工作，列在頁面最下方，顯示進度與狀態，可以「停止」。

## 11. 讓雲端模型當老師（MCP）

雲端強模型（例如 Claude Code）可以透過 MCP 操作平台，產生「老師軌跡」。

```powershell
claude mcp add cellgen-platform -- D:\STDcellgenerator\.venv\Scripts\python.exe -m cellgen_platform.mcp_server
```

* API 必須在執行中。MCP server 透過 HTTP 呼叫 API，操作者身分固定為 `cloud_model`。
* 工具有 `list_actions`、`list_cells`、`open_episode`、`act`、`episode_state`、`search_knowledge`。
* **機密 episode 與機密 netlist 會被拒絕。** 請讓老師只解開源 preset 或合成設計。
* 範例提示：「用 cellgen-platform 在 FinFET_4T_SH 上把 AOI22_X1 的 score 壓到最低，每一步說明理由，最後 finish。」

老師的軌跡只要通過驗證，就會進 SFT 資料集。

### 11.1 直接打 HTTP API

介面上每個按鈕都是呼叫 `http://localhost:8000/api/platform` 底下的 API，寫腳本或接其他工具時可以直接用。
完整 schema 在 <http://localhost:8000/docs>（OpenAPI），每個 action 的參數 schema 在 `GET /meta` 的 `actions`。

| 做什麼 | 方法與路徑 | Body／參數 |
|---|---|---|
| 列出 action、preset、solver option | `GET /meta` | |
| 列出 cell | `GET /cells?preset=FinFET_4T_SH` | |
| 開 episode | `POST /episodes` | `{"task": "...", "operator": "human", "config": {"preset": "FinFET_4T_SH", "cell": "AOI22_X1", "time_limit": 60}}`；可加 `"netlist_id"`、`"confidential": true`、`"split": "test"` |
| 執行一個 action | `POST /episodes/{id}/actions` | `{"action": "solve_full", "params": {}, "operator": "human", "note": "為什麼"}` |
| 看 episode（含每一步結果） | `GET /episodes/{id}` | |
| 推翻 agent 的一步 | `POST /episodes/{id}/override` | `{"rejected": {...}, "chosen": {"action": "...", "params": {...}}, "note": "理由"}` |
| 人接手 | `POST /episodes/{id}/take-over` | |
| 結束（等同 `finish`） | `POST /episodes/{id}/close` | `{"outcome": "success" 或 "abandoned", "summary": "..."}` |
| 事後標註 | `POST /episodes/{id}/relabel` | `{"hindsight_goal": "..."}` |
| 設為測試集／移回 | `POST /episodes/{id}/split` | `{"split": "test"}` 或 `"train"` |
| 重播 | `POST /episodes/{id}/replay` | |
| 交給地端 agent | `POST /agent/runs` | `{"episode_id": "ep_..."}` 用現有 episode；或不給 id、給 `"task"` 和 `"config"` 讓它自己開（操作者記為 `local_model`）。`"policy": "scripted"` 是腳本策略；`max_steps` 預設 12 |
| 看／停 agent | `GET /agent/runs/{run_id}`、`POST /agent/runs/{run_id}/stop` | |
| agent 這一輪會讀到的內容 | `GET /agent/brief/{episode_id}` | |
| 預測器排序 | `GET /predictor/rank/{episode_id}` | |
| 檢索知識 | `GET /knowledge/search?q=dummy` | 可加 `&episode_id=` 一起找相似案例 |
| 上傳 netlist | `POST /netlists` | `{"name": "...", "text": ".SUBCKT ...", "confidential": true}`（**預設就是機密**） |

一個完整的最小流程（Git Bash）：

```bash
API=http://localhost:8000/api/platform
EP=$(curl -s -X POST $API/episodes -H 'Content-Type: application/json' \
  -d '{"task":"lower wirelength","config":{"preset":"FinFET_4T_SH","cell":"AOI22_X1"}}' | python -c "import json,sys;print(json.load(sys.stdin)['id'])")
curl -s -X POST $API/episodes/$EP/actions -H 'Content-Type: application/json' -d '{"action":"solve_full"}'
curl -s -X POST $API/episodes/$EP/actions -H 'Content-Type: application/json' \
  -d '{"action":"finish","params":{"outcome":"success","summary":"first verified layout"}}'
```

求解類 action 的回應在 `result` 裡：`status`、`objective`（score）、`solver_objective`、`metrics`（`via_count`、`wirelength`、`cell_width`…）、`delta`、`verifier`（`pass` 與各項 `checks`）。
查詢類 action 的回應在 `response` 裡。中文的 `task` 請用 UTF-8 送出（Windows 上的 Python 客戶端可設 `PYTHONIOENCODING=utf-8`）。

## 12. 常見工作的做法

**我想看某顆 cell 能解到多好**
工作台 → 選 cell → 我自己操作 → `solve_full`。若狀態是 FEASIBLE（還沒證到最佳），就加長時限再解，或試試下一項的兩段式。

**大 cell 一次全解太慢**
1. `solve_placement_only`：幾秒內拿到合法擺放。
2. `route_with_placement`：只繞線。
3. 如果繞不通（INFEASIBLE），用 `unfix_instances names=[]` 放開，再用 `fix_instances`／`enable_mirror` 調擺放後重繞，或直接回 `solve_full`。**一定要先放開**：`route_with_placement` 釘住的擺放會一直保留，沒放開就 `solve_full` 也會是 INFEASIBLE。

這正是平台想讓 agent 學會的技能。

**資源少的製程上繞不出來**
在 `FinFET_3T_SH`、`FinFET_3T_SH_M1C3` 這類製程上，三、四個輸入的 cell（AOI21、OAI22）常常直接 INFEASIBLE。製程不能換、關掉的 track 也開不回來（`relax_rule` 和 `set_solver_option` 都碰不到它），能動的只有：

1. 改擺放：`fix_instances`、`enable_mirror`、兩段式。
2. 加 dummy：`enable_dummy_slots count=2`，cell 會變寬。測試裡 2 個 dummy 是能救回來的最少數量；允許 4 個時 solver 有時找得到更便宜的版面（AOI21：9076 → 9028）。
3. 都不行就 `finish outcome=abandoned`，在 summary 寫明這顆 cell 在這個製程上需要多少額外寬度。

放寬規則（`relax_rule`，或把 `MPO`、`m0_pin_separation` 這類選項調鬆）換來的版面不會通過驗證。

**我想知道某個參數對繞線的影響**
實驗區 → 繞線參數掃描，見 [§6.2](#62-繞線參數掃描固定-placement)。

**新製程有一條規則引擎沒有**
1. 先到開發區 → 積木代數，看能不能用代數組出來。
2. 組得出來：存進積木庫 → 開始證明 → 在 episode 裡用 `add_block` 或 `compose_block` 掛上。
3. 組不出來：佇列會記下缺的 primitive。到沙盒請 agent 用 Python 寫 plugin，跑 smoke，匯出 artifact。

**agent 做了一個我不同意的決定**
在時間軸那一步按「推翻這步」，寫理由，選正確動作。見 [§7.4](#74-步驟時間軸右欄下方)。

**我想知道地端模型這週有沒有進步**
訓練與評估 → 固定測試集評估 → 跑 `llm_both`，和上一筆比較驗證通過率、平均步數、每步改善。

**資料夠了，想讓預測器變準**
訓練與評估 → 推薦層 → 訓練新版本。

**我想確認資料庫可信**
Episodes → 選一筆 → 重播並比對。

## 13. 機密設計與資料

* 所有資料都在本機：`data/platform/`。
  * `episodes.sqlite`：episode、事件、結果、對話、playbook。
  * `runs/`：每次求解的輸出（`.res`、`.var`、PNG）。
  * `wiki/`、`netlists/`、`blocks/`、`models/`、`exports/`。
* 上傳 netlist 或開 episode 時可以標**機密**。機密的東西有三道限制：
  * 雲端入口（MCP，`cloud_model`）一律拒絕操作；
  * 資料集匯出預設排除；
  * 原始層只記 netlist 的 hash 與特徵。
* 平台可以完全離線執行：引擎、資料庫、前端、地端模型都不需要網路。
* 想從頭來過時，把 `data/platform` 改名搬走（例如 `data/platform-before-xxx/`，已被 `.gitignore` 排除），不要刪；平台會自動建立新的空資料夾。

## 14. 設定（環境變數）

全部都有預設值，不設也能跑。

| 變數 | 預設 | 用途 |
|---|---|---|
| `CELLGEN_PLATFORM_DATA` | `data/platform` | 資料根目錄 |
| `CELLGEN_ENGINE_SRC` | `engine` | 引擎原始碼位置 |
| `CELLGEN_LLM_BASE_URL` | `http://localhost:11434/v1` | 模型端點。指向本機 Ollama 時平台會改走原生 `/api/chat`，以便設定 context 長度 |
| `CELLGEN_AGENT_MODEL` | `qwen3:8b` | 地端 agent 的模型 |
| `CELLGEN_LLM_NUM_CTX` | `16384` | 呼叫 Ollama 時的 context 長度。低於約 8k 時 system prompt 會被悄悄截掉 |
| `CELLGEN_LLM_MAX_TOKENS` | `8192` | 模型一次最多回答多長。正常回答不到 3,500；沒有上限時，模型偶爾會想個不停，卡到 10 分鐘逾時 |
| `CELLGEN_LLM_REFLECTOR` | `0` | `1`：episode 結束後跑 ACE 反思器與整理器（會用 GPU，見 9.1） |
| `CELLGEN_REFLECTOR_ROUNDS` | `2` | 反思器自我修正的最多輪數 |
| `CELLGEN_DEFAULT_TIME_LIMIT` | `60` | 每次求解秒數上限 |
| `CELLGEN_DEFAULT_SEED` | `32` | 求解 seed |
| `CELLGEN_PLAYBOOK_THRESHOLD` | `3` | 策略升為已驗證需要的有效次數 |
| `CELLGEN_PREDICTOR_MIN_SAMPLES` | `30` | 預測器開始用模型（而非經驗平均）的樣本數 |
| `CELLGEN_EXPLORE_EPSILON` | `0.1` | agent 刻意探索的機率 |
| `CELLGEN_DRC_DECK` | 空 | KLayout DRC deck；未設定時驗證器回報 `not_configured` |
| `CELLGEN_MAX_PARALLEL_SOLVES` | `2` | 同時求解數 |

## 15. 疑難排解

| 症狀 | 原因與處理 |
|---|---|
| 開發區頂端紅字「the sandbox needs the opencode CLI…」 | 沒裝 opencode。`npm i -g opencode-ai` 或設 `CELLGEN_OPENCODE_BIN`。其他分頁不受影響 |
| 工作台顯示「Ollama 連不上」 | Ollama 沒在執行，或 `CELLGEN_LLM_BASE_URL` 不對。人工與腳本策略仍可用 |
| 顯示「（模型未安裝）」 | `ollama pull qwen3:8b`，或把 `CELLGEN_AGENT_MODEL` 改成已安裝的模型 |
| 求解失敗、log 有 `UnicodeDecodeError` | API 沒用 `-X utf8` 啟動 |
| `route_with_placement` 一直 INFEASIBLE | 這個擺放真的繞不通（常見於 AOI21／AOI22 和大 cell）。放開擺放（`unfix_instances names=[]`）改用 `solve_full`，或換擺放 |
| `solve_placement_only` 之後驗證「未通過」 | 正常：只有擺放、還沒繞線。接 `route_with_placement` |
| `route_with_placement` 失敗後，`solve_full` 也 INFEASIBLE | 擺放還釘著。先 `unfix_instances names=[]` 再 `solve_full` |
| `unfix_instances` 回錯誤「not pinned」 | 名稱拼錯（例如 `M0S0` 應為 `MM0S0`）。錯誤訊息會列出目前釘住的名稱 |
| 改了 `via_cost`，`solver_objective` 變好但「最佳分數」（API 的 `objective`）沒變 | 正常。score 用參考成本計價，旋鈕改不動它 |
| 驗證一直顯示「DRC deck 未設定」 | 沒有設 `CELLGEN_DRC_DECK`。其他檢查照常運作，這一項不會假裝通過 |
| playbook 條目一直是「候選」 | 有效次數未達門檻；多跑幾個 episode，或在 Playbook 手動升級 |
| 頁面出現「API offline」 | API 沒在執行。重新執行 `scripts\start.ps1` |
| `load_cell` 回錯誤「the process is fixed for this episode」 | 製程是 episode 的資源預算，不能中途換。要做另一個製程就開新的 episode |
| 用 `set_solver_option` 改了 `MPO` 或 `m0_pin_separation` 之後驗證未通過，`rules_intact` 列出一條規則 | 這些選項會關掉或放寬設計規則，和 `relax_rule` 一樣不算數。把選項改回製程的設定 |
| 驗證的 `lvs` 未通過，寫「open: net X is in 2 pieces」或「short」 | 版面的實際連線和 netlist 不符。solver 判為合法卻 LVS 失敗時，會記成模型缺口，請回報 |

## 16. 已知限制

* 引擎在同一設定下只保證指標可重現，版面幾何可能不同；重播只比 status 與 objective。
* `resolve_window` 只在擺放層級放開視窗；繞線每次整體重算。
* 引擎有 GDS 輸出程式（`engine/src/cellgen/postprocess/gds_*_SH.py`），但平台還沒有在求解後呼叫它，所以 DRC 要等平台接上 GDS 輸出、加上製程 deck 才能跑。
* LVS 是邏輯層的：從版面幾何重建連線和 netlist 比對，支援 FinFET、CFET、QFET。上下排 source/drain 的合併與 gate cut 依引擎 GDS 輸出程式的畫法判定；在 GDS 上做實體 LVS 不在平台範圍內。
* Agent Lightning 的訓練器需要 Linux／WSL2＋GPU；本機只提供 adapter 與任務匯出。
* CFET 在改過 via 成本時無法精確分辨長 via，那一步的 score 記為空值，不亂猜。
* 目前的測試集太簡單，評估分不出變體好壞。

各模組的完成度與待辦，請看架構圖 [platform-architecture.svg](platform-architecture.svg)。
