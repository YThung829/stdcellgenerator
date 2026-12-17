# Agent-native P&R 平台：系統分析

對應規格文件《Agent-native P&R 平台設計規格》(Dec 18, 2026)。本文只做**系統分析、模組安排、scenario 盤點與現成方案調研**，不含實作。

---

## 0. 三個關鍵判斷（先講結論）

### 判斷一：四個支柱不是四個新系統，其中兩個就是你已經在做的兩區

規格文件把「資料收集器」列為獨立支柱，實作上這會變成重複建設。真實對應是：

| 規格的支柱 | 在你的系統裡其實是 |
|---|---|
| 資料收集器 | **實驗區**打開 episode 記錄。實驗區的本職就是大量產生 (state, action, Δresult) |
| 顯式大腦 | **開發區**的產出物沉澱處。人跟 agent 討論出來的結論，就是 playbook 條目 |
| 隱式大腦 | 地端模型的外掛權重（LoRA），由上面兩者的資料訓練 |
| RL 迴圈 | 不是模組，是前三者接起來以後的性質 |

**所以不要另外蓋一個「資料收集平台」。** 該做的是把兩區的每個操作改成走同一組 Action API，記錄自然就有了。這是省掉一整個子系統的判斷。

### 判斷二：積木代數是成敗關鍵，而且現在的 plugin 機制還不夠

你說的「CP-SAT 限制式裡面的元件都會被拆成一個個積木，盡量用組合可以組出新的」—— 這是整個設計裡最關鍵、也最沒有現成方案的一塊。

repo 現在的 `@constraint` 機制（`engine/src/cellgen/plugins/registry.py`）是**不透明的 Python 函式**：有 id、stage、tech、params，但函式體是任意程式碼。這能掛載，**但不能組合**，也不能驗證、不能去重、不能做 action masking。

要達到你要的效果必須再往下拆一層，變成一套**有限的 constraint 代數**（§2.2）。這件事做對，agent 只能產出合法組合，RL 才有 action masking 可用；做不對，就退化成「agent 寫 Python」，那整個可驗證性就沒了。

### 判斷三：規格文件階段 1 的關卡，在這個 repo 上已被量測為做不到

規格文件寫：

> 關卡：任一 episode 可從資料庫重播出完全相同的結果。

而 `docs/solve-reproducibility.md`（2026-08-18 實測）的結論是：

- **objective 每次都一樣；geometry 每次不一樣。** 四次同條件求解出現三種不同 layout。
- `num_search_workers=1` **會被 `model_preset` 2 靜默覆寫**成 `max(..., 8)`，設了沒用。
- `deterministic_solve=true` **不保證** 重複求解 layout 相同。

這不是小問題：規格文件「存 action 序列就能重建任何中間狀態，不必每步存完整 layout」的資料設計，前提在這個 engine 上**不成立**。對策見 §2.3。**這是進入實作前必須先處理的事。**

---

## 1. 現況盤點：repo 已經有的地基

分析前先確認手上有什麼（都是直接讀 code 確認的，不是推測）：

| 已有 | 位置 | 對四支柱的意義 |
|---|---|---|
| CP-SAT 核心（placer + router） | `engine/src/cellgen/` | 支柱基礎 |
| 三種製程架構 | `engine/src/cellgen/archit/{FinFET,CFET,QFET}/` | 多製程驗證場 |
| constraint plugin registry（5 個 stage） | `plugins/registry.py`, `hooks.py` | **積木的雛形**，需再拆一層 |
| MCP server（6 個 tool） | `engine/src/cellgen/mcp/server.py` | **Action API 的雛形** |
| 自動產生的 constraint 撰寫指南 | `engine/AGENTS.md` | agent 的 context 來源 |
| 開發區（E2B 沙盒 + opencode） | `services/api/`, `apps/web` | 操作者入口 |
| 實驗區（批次 run、artifact、指標） | `services/api/cellgen_api/experiments.py` | **資料收集器本體** |
| 製程 IR ×3（繞線視角／光罩疊構／遷移） | `tools/routing-ir/`, `tools/stack3d/` | Process/Grid 的機器可讀輸入 |
| 重現性實測 | `docs/solve-reproducibility.md` | 見判斷三 |

現有 MCP tools：`describe_context`、`list_plugins`、`list_builtin_constraints`、`validate_constraint`、`run_smoke`、`export_constraint`。

**盤點結論：** 規格文件階段 1 的六項裡，你已經有四項的雛形。缺的是 **(a) 積木代數、(b) 獨立驗證器、(c) episode 記錄器**。這比從零開始樂觀得多。

---

## 2. 系統分析

### 2.1 兩區的職責切分

| | 開發區 | 實驗區 |
|---|---|---|
| 產出什麼 | **能力**：新製程架構、新 constraint 積木 | **資料**：episode |
| 主要操作者 | 人 + 雲端強模型（討論、設計） | 自動探索 + 地端 agent（大量跑） |
| 單位 | 一次對話 → 一個 artifact | 一次 sweep → N 個 episode |
| 對大腦的關係 | **寫入**顯式大腦 | **餵養**隱式大腦 |
| 成功標準 | 新架構能解出合法 cell | 指標有改善、資料可用 |
| 時間尺度 | 小時～天 | 分鐘，但要能跑整夜 |

兩區共用：Action API、CP-SAT 核心、獨立驗證器、episode 資料庫。

**關鍵設計約束：**開發區沙盒裡的操作**也要**走 Action API 並記錄。否則最有價值的資料（專家在設計新 constraint 時的思路與試錯）會全部流失 —— 而那正是你要蒸餾的東西。

### 2.2 核心技術賭注：constraint 積木代數

#### 問題

現在新增一個 constraint = 寫一個 Python 函式。agent 可以寫，但系統無法回答這些問題：
- 這條 constraint 跟已有的某條是不是同一件事？（去重）
- 它合法嗎？（驗證）
- agent 現在可以合法做哪些動作？（action masking，RL 必需）
- playbook 裡那條知識適用於哪些 constraint？（檢索）

#### 提案：四元組代數

把 constraint 拆成四類積木，一條 constraint 是它們的組合：

```
Selector  ::= nodes(layer, rows, cols, tier, parity=gate|sd)   # 選一組 grid 節點
            | edges(...)                                        # 選一組邊
            | instances(type, net)                              # 選一組元件
            | net(pattern) | window(x0,y0,x1,y1)
            | union | intersect | diff | shift(d) | neighbors(k)   # 組合子

Relation  ::= count(S) {<=,>=,==} k
            | spacing(S1,S2) >= d        | aligned(S1,S2,axis)
            | symmetric(S1,S2,axis)      | exclusive(S1,S2)
            | enclosed(S1,S2,margin)     | ordered(S1,S2,axis)
            | implies(A,B)               | connected(net,S)
            | iff(name, A)                # 把關係具名成變數供後續引用 ※見下

Scope     ::= forall(v in S) | exists(v in S) | per(row|col|net|instance)

Strength  ::= hard | soft(weight)
```

一條 constraint ＝ `Scope → Relation(Selector...)` ＋ `Strength`。

範例，「同一 column 上 via 不超過 2 個」完全不需寫 code：

```json
{ "scope":    {"per": "col"},
  "relation": {"count": {"select": {"nodes": {"layer":"V0", "col":"$col"}},
                         "op": "<=", "k": 2}},
  "strength": "hard" }
```

#### 這樣拆帶來什麼

| 能力 | 為什麼成立 |
|---|---|
| **組得出來就不用寫 code** | 絕大多數 DRC 類規則都是 selector × relation |
| **正規化去重** | 組合式可以排序成 canonical form，直接比對 |
| **action masking** | 合法組合是可枚舉的，RL policy 不會學到違法動作 |
| **知識可定位** | playbook 條目指向 primitive，不是指向自由文字 |
| **人看得懂** | 製程工程師看 JSON 就知道在限制什麼 |

#### 「補積木」要是一個有儀式感的事件

組不出來時才新增 primitive。這應該**罕見且需 review**，並強制記錄：是哪個 episode 證明組不出來、新 primitive 的語意、以及它跟現有 primitive 為何不重疊。

**由此得到開發區最重要的 KPI：積木覆蓋率**

> 新 constraint 需求中，靠組合即可滿足的比例。

這個數字隨時間上升 = 代數正在收斂；一直持平 = 積木選錯了。這是少數能客觀說明「平台有沒有變強」的指標，建議第一天就開始量。

#### 風險

這是整個設計裡最可能做砸的一塊。primitive 選太少 → 什麼都組不出來；選太多 → 跟寫 Python 沒兩樣。

#### ✅ 覆蓋率實驗已完成，結論在此

本文初稿建議「先做覆蓋率實驗再定 primitive 清單」。**實驗已做完**，完整報告見
[`tools/constraint-algebra/README.md`](../../tools/constraint-algebra/README.md)，可用
`python tools/constraint-algebra/coverage.py` 重算、`--verify` 對照原始碼。

把三個架構的 50 條 built-in constraint 逐一改寫後：

| 分類 | 數量 | 占比 |
|---|---:|---:|
| 可組合（不必寫 code） | 20 | 40% |
| 需補 primitive | 16 | 32% |
| 模型骨架（**設計上不進代數**） | 9 | 18% |
| 非 constraint（建變數／剪域／目標界） | 5 | 10% |

**覆蓋率 = 20/36 = 56%**（分母只算代數該負責的規則層）。整套代數**只要 16 個
primitive**：已用到 10 個，要新增 6 個。

實驗推翻了上面提案的一個缺漏：**原本只有 `implies`，但 engine 大量使用雙條件
reification**（sharing 變數 ⟺ 幾何條件），單向蘊含表達不了。`iff` 一個就擋住
7 條，比其他五個加起來還多 —— 所以上面的 Relation 清單已補上它。

另一個發現同樣重要：**28% 的 built-in 根本不該進代數**（模型骨架 + 非 constraint）。
代數不必是通用的，只要覆蓋規則層。這讓 primitive 數量壓得住。

分階段建議：先做 `iff` + `segment_end` + `run_length`，三個換到 **89%**；
剩下三個邊際效益遞減，等真的遇到再補，正好當「補積木」流程的第一批練習題。

### 2.3 重播假設不成立，資料設計要跟著改

承判斷三。對策有兩條路：

| 方案 | 做法 | 代價 | 建議 |
|---|---|---|---|
| A. 修 determinism | 改 `model_preset`，讓 `num_search_workers=1` 生效，並補完整 tie-breaking 順序 | 求解變慢（可能數倍）；`solve-reproducibility.md` 明說這需要 engine 改動而非 config | ❌ 不划算 |
| B. 存結果，不靠重播 | 每步存**解向量**（instance 位置/方向 + net 路徑），不存 GDS | 每步幾 KB，可接受 | ✅ **建議** |

採 B 的話，規格文件那條原則要改寫成：

> ~~存輸入＋版本＋action 序列就能重建任何中間狀態~~
> → **存輸入＋版本＋action 序列＋每步的解向量**。重播用來重算**特徵**（這是確定性的），不用來重建幾何。

連帶影響，一併釘死：
- reward **一律從儲存的結果算**，不可重解重算，否則同一個 episode 的 reward 會飄。
- 固定測試集的 A/B 比較，比**指標**，不比 layout 幾何（這點 `solve-reproducibility.md` 已就實驗區結論過）。
- 階段 1 關卡改成：**「重播能得到相同的 objective 與相同的驗證器結論」**，而不是相同的 layout。這個關卡是過得了的。

### 2.4 地端模型有三種型態，不要混為一談

你說「地端模型可以用我的 ollama 啟動一個 qwen」、「local agent 會外掛權重」。這兩句話其實橫跨三個不同的執行環境：

| 角色 | 跑什麼 | 用途 |
|---|---|---|
| **服務** | Ollama + Qwen + LoRA adapter | 開發區/實驗區實際在用的 agent |
| **訓練** | vLLM / HF transformers（Ollama 做不到） | SFT、DPO、RL 更新權重 |
| **橋樑** | **LoRA adapter** | 就是你說的「外掛權重」 |

迴圈長這樣：

```
Ollama 服務 qwen + adapter_vN
      ↓ 產生 episode
episode 資料庫
      ↓ 驗證器過濾 → SFT/DPO
訓練機（vLLM/verl）產出 adapter_vN+1
      ↓ 轉檔 + ollama create
固定測試集 A/B：贏了才上線
```

**要先驗證的風險點：** Ollama 的 `Modelfile` 有 `ADAPTER` 指令，但社群資料對它接受的格式說法不一（一說可直接吃 safetensors adapter 目錄，一說要先用 llama.cpp 轉成 GGML/GGUF）。這條路不通的話整個隱式大腦就要換serving 方案（改用 vLLM 直接服務）。**建議第一週就花半天做這個 spike** —— 成本極低，但它決定了架構。

### 2.5 「自己調 placement 讓繞線乾淨好繞」是真正的北極星

你的終極目標不是「繞得出來」，而是「繞得乾淨」。這對設計有三個具體含義，必須現在就決定，不能等到階段 3：

1. **reward 不能只有二元的 routed / not routed。** 要有*繞線裕度*：congestion 峰值、rip-up 次數、繞線用掉幾層、有多少 net 被迫繞遠。只有二元訊號的話，RL 幾乎學不動（reward 太稀疏）。
2. **action space 必須含 placement 動作。** 若 agent 只能動繞線參數，它永遠學不會「調 placement」這件事。
3. **最有價值的單一模型是「不繞線就預測可繞性」的 placement scorer。** 有了它，agent 可以在 placement 階段就篩掉壞解，不必每次都付繞線的時間成本。這其實就是隱式大腦 #1（動作效果預測器）套用在 placement 上，建議把它列為隱式大腦的**第一個**而非第二個目標。

---

## 3. 元件模組

分七層。**「現成」欄是本次調研的結果；標 🔨 的是沒有現成方案、必須自建的。**

### L0 — 求解核心

| # | 模組 | 職責 | 現成方案 | 狀態 |
|---|---|---|---|---|
| M1 | CP-SAT 模型建構器 | grid/DRC → 變數與 constraint | OR-Tools CP-SAT | 已有 |
| M2 | **積木代數** | constraint primitive 的定義、組合、正規化、驗證 | 🔨 **無現成，自建** | **新建・最關鍵** |
| M3 | Process/Grid | 製程 → 離散格點 | 🔨 自建，但 `tools/routing-ir/` 已是輸入格式 | 部分已有 |
| M4 | 可選決策變數 | mirror / dummy 的開關 | 🔨 自建（規格 §老手技巧） | 新建 |
| M5 | 視窗切割（LNS） | 固定視窗外變數，只重解視窗內 | OR-Tools 原生支援 hint/fix | 新建 |

### L1 — 獨立驗證器

| # | 模組 | 職責 | 現成方案 | 狀態 |
|---|---|---|---|---|
| M6 | DRC | 完整規則檢查 | **KLayout**（`klayout -b -r deck.drc -rd in=... -rd out=...`） | 新建（接線） |
| M7 | LVS | 連接性比對 | **Netgen / Magic** | 新建（接線） |
| M8 | 差異回饋 | 驗證器抓到但 CP-SAT 沒擋住的 → 待辦 | 🔨 自建（很薄） | 新建 |

> KLayout 批次模式要用 `-rd` 傳入出入檔路徑，不能像 GUI 那樣直接給檔案參數。open_pdks 的 sky130 / gf180mcu deck 就是這個寫法，可直接當範本。

### L2 — 操作入口

| # | 模組 | 職責 | 現成方案 | 狀態 |
|---|---|---|---|---|
| M9 | Action API | 唯一入口，12 個 action | FastAPI | 部分已有 |
| M10 | MCP server | 把 Action API 包成 tools | **FastMCP** | **雛形已有**（6 tools） |
| M11 | 記錄器 | 每次呼叫寫 episode | 🔨 自建（薄層） | 新建 |
| M12 | 操作者身分 | human / cloud / local / auto | 🔨 自建 | 新建 |

### L3 — 資料

| # | 模組 | 職責 | 現成方案 | 狀態 |
|---|---|---|---|---|
| M13 | Episode store（EDA 側） | 原始/事件/結果層 | **PostgreSQL**；大陣列走 Parquet + DuckDB | 新建 |
| M14 | LLM trace（對話側） | 推理、tool call、SFT 匯出 | **Langfuse**（MIT，可自架） | 新建 |
| M15 | **特徵萃取器** | congestion 熱圖、熱點描述、DRC 分布 | 🔨 **無現成，自建** | 新建 |
| M16 | 版本戳 | 工具/PDK/constraint 模型/action/prompt 版本 | 🔨 自建 | 新建 |

> M13 與 M14 以 `episode_id` 對接。**不要用 Langfuse 存 EDA 指標**（它不是為數值時序設計的），也不要自己寫 LLM trace（Langfuse 已經做完，含 SFT 匯出）。

### L4 — 顯式大腦

| # | 模組 | 職責 | 現成方案 | 狀態 |
|---|---|---|---|---|
| M17 | Playbook（增量更新） | 策略條目 + 有效/有害計數 | **ACE**（`ace-agent/ace`，ICLR 2026） | 新建 |
| M18 | Wiki | 概念知識，人可審 | markdown + 本地全文檢索 | 新建 |
| M19 | 案例檢索 | 熱點特徵相似度 | **pgvector** | 新建 |
| M20 | Lint | 回算成功率、標記過期 | 🔨 自建（薄） | 新建 |

### L5 — 隱式大腦

| # | 模組 | 職責 | 現成方案 | 狀態 |
|---|---|---|---|---|
| M21 | **Placement 可繞性預測器** | placement → 預測可繞性 | PyTorch (+PyG) | 新建・**優先** |
| M22 | 動作效果預測器 | (state, action) → Δ指標 | PyTorch | 新建 |
| M23 | 熱點成因分類器 | 熱圖 → 成因類型 | PyTorch（CNN 即可） | 新建 |
| M24 | 地端 LLM 服務 | 服務 agent | **Ollama + Qwen3**（8B 起手／14B 平衡／32B 高品質） | 新建 |
| M25 | 訓練管線 | SFT → DPO | **LLaMA-Factory** 或 **TRL**；單卡用 **Unsloth** | 新建 |
| M26 | Adapter 發布 | adapter → Ollama | Modelfile `ADAPTER` ⚠️ 格式待驗證 | 新建 |

### L6 — RL

| # | 模組 | 職責 | 現成方案 | 狀態 |
|---|---|---|---|---|
| M27 | Agent 層 RL | 用真實 harness 訓 agent | **Agent Lightning v1.0**（MS，約 3,500 行，走 LLM proxy，底層 verl） | 新建 |
| M28 | 幾何層 RL | placement/routing 局部修改 policy | **Gymnasium + Stable-Baselines3** | 新建 |
| M29 | Action masking | 遮掉違法動作 | 由 M2 積木代數供給 | 新建 |

> Agent Lightning v1.0 的賣點正好符合需求：**不改 agent 程式碼**，把 model call 透過 LLM proxy 路由，所以訓練的就是部署的那個 agent。這省掉「為了 RL 重寫一套 agent」的最大隱形成本。

### L7 — 介面與評估

| # | 模組 | 職責 | 現成方案 | 狀態 |
|---|---|---|---|---|
| M30 | 開發區 UI | 人跟 agent 討論、沙盒測試 | 已有雛形 | 部分已有 |
| M31 | 實驗區 UI | 批次 sweep、指標比較 | 已有 | **已完成** |
| M32 | **評估台** | 固定測試集 A/B | 🔨 **無現成，自建** | 新建・**必要** |
| M33 | 事件串流 | agent 推理串流、人工核准 | AG-UI（選用） | 延後 |

### 自建 vs 現成總結

33 個模組中，**真正沒有現成方案、必須自建的只有 6 個**：

| 🔨 | 為什麼沒有現成的 |
|---|---|
| **M2 積木代數** | 這是你這個領域特有的抽象，沒人做過 |
| **M3 Process/Grid** | 製程離散化是領域知識（但你的 routing IR 已經做掉一半） |
| **M15 特徵萃取器** | EDA 狀態如何向量化，沒有標準答案 |
| M8 差異回饋 / M20 Lint | 很薄，各一兩百行 |
| **M32 評估台** | 「怎麼證明大腦有用」必須自己定義 |

其餘 27 個都有成熟的開源方案。**這是個好消息，也說明工程重心該放哪裡。**

---

## 4. Scenarios

分四組。每個 scenario 標註會用到哪些模組，以及它對四支柱的貢獻。

### A 系列 — 開發區

| # | Scenario | 流程 | 關鍵模組 |
|---|---|---|---|
| **A1** | **新製程架構上線** | 工程師口述概念 → 填 routing IR → agent 產 grid/constraint 骨架 → 沙盒解 INV_X1 → 驗證器過 → 匯出 artifact | M3, M2, M6, M9 |
| **A2** | **新 constraint 靠組合做出來** | 「同一 column via ≤ 2」→ agent 查積木庫 → `per(col) → count(nodes(V0)) ≤ 2` → 驗證 → 入庫，**不寫任何 code** | **M2**, M9 |
| **A3** | **組不出來 → 補積木** | 「相鄰兩 row 的 M0 要對齊同一 track」→ 查無 `aligned` primitive → agent 提案 → 人 review → 入庫並記錄理由與 episode ID | **M2**, M17 |
| **A4** | **DRC 規則雙寫一致性** | 新 spacing rule 同時寫成 CP-SAT constraint 與 KLayout deck 條目；兩邊結論不一致即為 bug | M2, M6, M8 |
| **A5** | **不可行解除錯** | CP-SAT INFEASIBLE → 用 assumption 取 unsat core → 指出互斥的 constraint 組 → 建議 relax 哪條 | M1, M9 |
| **A6** | **跨架構移植 constraint** | FinFET 上的 constraint 搬到 CFET：代數形式下大多只需換 selector 的 tier/layer 參數 | **M2**, M3 |

### B 系列 — 實驗區

| # | Scenario | 流程 | 關鍵模組 |
|---|---|---|---|
| **B1** | **繞線參數掃描** | 固定 placement，掃 objective 權重／track 數／via 上限 → Pareto 前緣 | M31, M13 |
| **B2** | **Netlist 批次產 layout** | 一批 SPICE netlist 全跑 → 成功率／面積／線長報表 | M31, M6 |
| **B3** | **跨製程架構對比** | 同 netlist 跑 FinFET/CFET/QFET 比指標（直接用現有三份製程 IR） | M3, M31 |
| **B4** | **難題產生器（冷啟動主力）** | 自動擾動既有設計：縮面積、加 pin、提密度 → 製造繞不出來的案例 | M13, M15 |
| **B5** | **回歸測試** | constraint 模型改版後，固定測試集重跑，確認沒退步（**比指標不比幾何**，見 §2.3） | **M32** |
| **B6** | **整夜自動探索** | 閒置算力系統性試各種 action 組合，全程記錄成功與失敗 | M9, M11, M13 |

### C 系列 — 大腦與 RL

| # | Scenario | 流程 | 關鍵模組 |
|---|---|---|---|
| **C1** | **顯式檢索** | 遇到 congestion 熱點 → 查 playbook + 相似案例 → 候選 action 排序 | M17, M19, M15 |
| **C2** | **Playbook 增量更新** | episode 結束 → reflector 萃取教訓 → curator **增量**更新條目計數（禁止整份重寫） | **M17** |
| **C3** | **知識 lint** | 定期回 episode 資料庫重算成功率，對不上就標記；版本更動時標記待驗證 | M20, M13 |
| **C4** | **人推翻 agent** | 工程師否決建議並手動操作 → 特別標記為高價值專家樣本 | M11, M12 |
| **C5** | **蒸餾上線** | 雲端老師在開源 PDK 跑 → 驗證器過濾 → SFT → DPO → 固定測試集 A/B → 贏了才換 adapter | M25, M26, **M32** |
| **C6** | **隱式推薦** | 動作效果預測器排序候選 action，保留少量探索 | M22 |
| **C7** | **北極星：agent 自己調 placement** | agent 看 placement 就預測難繞處 → 主動調整 → 繞線一次過且裕度大 | **M21**, M27 |

### D 系列 — 跨區／營運

| # | Scenario | 說明 |
|---|---|---|
| **D1** | **開發區成果進實驗區** | 新 constraint artifact 匯入實驗區做大規模驗證（現有 artifact 機制已支援） |
| **D2** | **保密邊界** | 雲端強模型只能碰開源 PDK／合成設計；客戶設計只存特徵，原始檔不出內網 |
| **D3** | **版本換代** | PDK 或 constraint 模型改版 → 自動標記受影響的 playbook 條目待重驗 |
| **D4** | **能力證明** | 對主管／客戶展示：固定測試集上 純地端 → +顯式 → +隱式 的三條曲線 |

---

## 5. 待決問題

實作前需要你拍板。按影響大小排序：

| # | 問題 | 為什麼現在就要決定 |
|---|---|---|
| 1 | **積木代數的 primitive 清單** —— ✅ 覆蓋率實驗已完成，提案為 16 個（10 已用 + 6 新增），先做 `iff`/`segment_end`/`run_length` 三個到 89%。**待你確認這個清單** | 它決定了 action space、RL masking、知識表示，**改動成本最高** |
| 2 | **接受 §2.3 的方案 B（存解向量）嗎？** | 決定資料 schema；現在不定，後面整批資料要重收 |
| 3 | 第一個試驗問題：電晶體層級 cell／SRAM 周邊／routing 視窗修復？ | 決定 grid 規模與 action 粒度 |
| 4 | PDK：開源（SKY130 等）還是公司內部？ | 決定雲端老師能不能用（保密邊界） |
| 5 | **「乾淨好繞」的量化定義** | reward 設計的前提，見 §2.5 |
| 6 | 地端 GPU 規格 | 決定 Qwen3 用 8B／14B／32B，以及能不能自己訓 |
| 7 | 輸入格式：LEF/DEF、GDS、SPICE netlist，還是現有自訂格式？ | 介面定義 |
| 8 | 客戶設計的保留政策與權限 | 法遵前提 |

### 建議的前置實驗（進入階段 1 之前）

兩個都很便宜，但各自能擋掉一個高成本的錯誤方向：

1. ~~**積木覆蓋率實驗**~~ — ✅ **已完成**，見 [`tools/constraint-algebra/`](../../tools/constraint-algebra/)。結論：覆蓋率 56%，需 16 個 primitive。
2. **Ollama adapter spike（半天）** — 驗證 `Modelfile` 的 `ADAPTER` 吃不吃得下你們訓出來的 LoRA。不通的話 serving 要改用 vLLM，這會影響 M24/M26 的整個設計。

---

## 6. 風險

| 風險 | 影響 | 對策 |
|---|---|---|
| **積木代數設計失敗** | 退化成 agent 寫 Python，失去驗證與 masking | ✅ 覆蓋率實驗已完成（56%／16 個 primitive）；primitive 寧少勿多 |
| **重播假設錯誤**（已實測） | 資料設計錯誤，reward 飄移 | §2.3 方案 B；reward 只從儲存結果算 |
| Ollama adapter 不可用 | 隱式大腦無法上線 | 半天 spike 先驗；備案 vLLM |
| CP-SAT 規模上限 | 問題一大就解不動 | 限定 cell／小區塊／視窗；每次求解設時間上限 |
| 模型與真實製程落差 | agent 學會鑽漏洞（Goodhart） | 獨立驗證器當最終裁判（M6/M7），差異回寫 constraint |
| 冷啟動沒資料 | 隱式大腦訓不動 | 先做顯式大腦 + B4 難題產生器 + B6 自動探索 |
| reward 太稀疏 | RL 學不動 | §2.5：用繞線裕度而非二元訊號 |
| 知識崩塌 | LLM 反覆重寫讓細節流失 | ACE 原則：只允許增量更新 |
| 評估太慢 | 探索步數不足 | 視窗重解、surrogate（M21/M22）、多層級驗證 |
| **無法證明有效** | 說不清大腦有沒有幫助 | M32 評估台列為階段 1 必要項，不可延後 |

---

## 附錄：調研出處

| 主題 | 出處 |
|---|---|
| Agent Lightning v1.0 | [MS Research blog](https://www.microsoft.com/en-us/research/blog/agent-lightning-adding-reinforcement-learning-to-ai-agents-without-code-rewrites/)、[arXiv 2508.03680](https://arxiv.org/abs/2508.03680) |
| ACE（顯式大腦） | [arXiv 2510.04618](https://arxiv.org/abs/2510.04618)（ICLR 2026）、[ace-agent/ace](https://github.com/ace-agent/ace) |
| Langfuse 自架與匯出 | [self-hosting](https://langfuse.com/self-hosting)、[export & fine-tuning](https://langfuse.com/docs/export-and-fine-tuning) |
| KLayout 批次 DRC | [DRC basics](https://klayout.de/doc/manual/drc_basic.html)、open_pdks sky130/gf180mcu deck |
| Ollama tool calling | [docs.ollama.com/capabilities/tool-calling](https://docs.ollama.com/capabilities/tool-calling) |
| Ollama LoRA adapter | ⚠️ 僅社群教學，格式說法不一 —— 故列為待驗證 spike |

**可信度分級：** repo 現況（§1）與重現性結論（§2.3）是直接讀 code／讀實測文件得到的，可信；外部方案（§3「現成」欄）來自本次網路調研，附出處但未逐一實測；§2.2 的積木代數、§2.5 的北極星推論是設計提案，需你判斷。
