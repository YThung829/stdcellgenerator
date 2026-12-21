# 知識原生系統（Knowledge-Native System）設計規範

版本 0.1（2026-12-21）。參考實作：CellGenerator 平台（`services/platform/`，對照表見 `reference/cellgenerator.md`）。

本文件規定「知識原生系統」**必須有什麼、不准做什麼**。架構的運作方式在 `ARCHITECTURE.md`；coding agent 的操作流程在 `SKILL.md`。

規範用語：**MUST**（必須）、**MUST NOT**（不得）、**SHOULD**（應該，若不做要寫理由）、**MAY**（可以）。

---

## 1. 定義

**知識原生系統**是這樣的應用：它被設計成每一次使用都會留下可學習的經驗，而系統用這些經驗持續變好。

拿它跟常見做法對照：

| | 接上 agent 的應用（agent-attached） | 知識原生系統 |
|---|---|---|
| agent 的角色 | 外掛的操作者，用完即走 | 眾多操作者之一，和人走同一條路 |
| 互動記錄 | 除錯用 log，格式隨意 | 有型別的 episode，是一等資料 |
| 誰判斷對錯 | agent 自己說、或沒人判斷 | 獨立驗證器 |
| 系統怎麼變好 | 工程師改 prompt、改程式 | 經驗自動流入多層知識，再回到下一次操作 |
| 資料能不能拿來訓練 | 事後清洗，通常不能 | 從第一天就是訓練資料 |

**資料飛輪（flywheel）**：操作 → episode → 驗證 → 知識 → 更好的操作 → 更多、更好的 episode。一個系統「飛輪有在轉」的判定見 §6。

### 1.1 名詞

| 名詞 | 意思 |
|---|---|
| Operator（操作者） | 會改變系統狀態的任何一方：人（透過 UI）、雲端大模型、地端模型、腳本、批次探索器 |
| Task（任務） | 一件有明確目標、做完可以被判對錯的工作，例如「把這個 cell 擺繞完」 |
| Action（動作） | 對狀態的一次有型別、有版本的改變，例如 `set_objective_weights` |
| State（狀態） | 某個時刻任務的完整設定；可由初始狀態加上依序套用的 action 重建 |
| Episode | 一次任務從開始到結束的完整記錄：目標、初始狀態、事件序列、結果、對話、結局 |
| Verifier（驗證器） | 不信任操作者、也不信任求解器自身帳目的獨立檢查 |
| Score（分數） | 操作者改不動的品質數字，跨 episode 可比 |
| Knowledge item（知識條目） | 一條可被顯示給操作者、可被計分的經驗，例如 playbook 條目 |
| Tier（知識層） | 知識存放的形式與更新速度：顯式、隱式、權重 |
| Split（分割） | episode 屬於 train 還是 test；test 只當裁判 |
| Data class（資料等級） | episode 的機密等級，決定能不能出地端、能不能匯出 |

---

## 2. 十條原則

### P1　單一動作路徑

所有會改變狀態的操作 **MUST** 經過同一組有型別、有版本號的 Action API。UI 只是一種操作者，**MUST NOT** 有繞過 Action API 直接改狀態的後門。

> 為什麼：人走側門，人的操作就學不到；人和 agent 走不同路，兩者的資料就不能放在一起訓練。

### P2　Episode 是基本單位，記錄只增不改

每個 task **MUST** 對應一個 episode。事件 **MUST** append-only；任何一步的狀態 **MUST** 能由初始狀態加上事件重建（event sourcing）。事後的修改（改標籤、改 split、重訂目標）**MUST** 記成新的事件或欄位，不得覆寫原事件。

### P3　獨立驗證器

每個會產生結果的動作 **MUST** 經過驗證器。驗證器：

- **MUST NOT** 由正在執行的操作者呼叫時被關閉、放寬或替換；任務開始後，決定對錯的規則 **MUST** 鎖定。
- **MUST** 把「沒檢查」和「檢查通過」分開回報（`not_configured` 不是 pass）。
- **SHOULD** 從結果本身重新推導，而不是讀求解器自己的帳目。

### P4　操作者改不動的分數

如果結果有品質高低，**MUST** 有一個在參考條件下計算的分數，讓「調低成本參數假裝變好」無效。算不準時 **MUST** 回報為缺值，不得給一個錯的數字。

### P5　多層知識，各有速度

系統 **MUST** 至少有顯式知識層；**SHOULD** 依資料量逐步加上隱式層和權重層。

| 層 | 形式 | 更新速度 | 起步所需資料量（經驗值） |
|---|---|---|---|
| 顯式 | 人讀得懂的條目：條件 → 建議，帶計數與證據 | 每個 episode 結束 | 數十個 episode |
| 隱式 | 學出來的預測器，例如「這個動作在這個狀態下的效果」 | 每天或每批 | 數百到數千個步驟 |
| 權重 | 微調後的模型（SFT、DPO、RL） | 每週或每個版本 | 數千個 episode |

每一層 **MUST** 有版本，**MUST** 能回退。

### P6　歸因：記下操作者當時看到了什麼

當知識被提供給操作者時，系統 **MUST** 記錄提供了哪些條目（例如在簡報裡附上條目編號，並保存那份簡報）。

> 為什麼：沒有歸因，就不知道某條知識是幫了忙還是害了事，計數無從累積。

### P7　由證據升級，不由意見升級

知識條目的狀態（候選 → 確認 → 停用）**MUST** 只由驗證器支持的證據推動。模型的反思 **MAY** 提出新條目、**MAY** 標記條目有幫助或有害，但：

- 「有幫助」的標記 **MUST** 只在該 episode 有驗證通過的結果時才計數。
- 新條目 **MUST** 以候選身分進入，對操作者顯示時 **MUST** 標示為未驗證。
- 寫入 **MUST** 是增量操作（新增、計數、合併、停用），**MUST** 寫進日誌；合併與去重 **MUST** 由確定性程式執行，不由模型執行。

### P8　裁判與老師分開

episode **MUST** 有 split。test split **MUST NOT** 流入任何知識層或訓練資料。隱式層與權重層的新版本 **SHOULD** 由 test split 上的評估決定是否上線。

### P9　資料等級由系統強制

episode **MUST** 帶資料等級。機密資料 **MUST NOT** 被送往不被允許的模型或服務，**MUST NOT** 出現在匯出檔裡。這必須由程式強制，不能靠使用者記得勾選。

### P10　人的介入就是最好的教材；做不到的事也是資料

- 人接手、否決、修改 agent 的動作時，**MUST** 記成偏好資料（被否決的 vs 被選擇的）。
- 操作者想做、但動作空間表達不了的事，**SHOULD** 記成「模型缺口」（model gap），成為擴充動作空間的待辦。

---

## 3. 元件契約

以下用 Python 風格虛擬碼描述介面；實作語言不限。名稱可以不同，責任 **MUST** 有人負責。

```python
class ActionDef:
    name: str
    version: int                 # 改語意就升版；舊 episode 仍以舊版重播
    params: Schema               # 有型別、可產生 tool schema
    description: str             # 給模型看的說明
    readonly: bool               # 查詢類動作不改狀態，但仍記錄
    def apply(state, params, ctx) -> State   # 純函式；需要執行時透過 ctx.runner

class Runner:                    # 領域插件：把狀態變成結果
    def run(state) -> Result     # Result: status, metrics, artifacts, walltime

class Verifier:                  # 領域插件
    def check(state, result) -> Verdict   # Verdict: passed, checks{name: pass|fail|not_configured}, gaps[]

class Scorer:                    # 領域插件
    def score(state, result) -> float | None   # 參考條件下的分數；算不準回 None

class Featurizer:                # 領域插件：給檢索與預測器用
    def featurize(state, result) -> (vector, summary_text, tags)

class EpisodeStore:              # 框架核心
    def create(task, goal, operator, initial_state, split, data_class) -> episode_id
    def execute(episode_id, action, params, operator) -> Step   # 套用、執行、驗證、計分、記錄，一次完成
    def record_message(episode_id, role, content, ...)            # 對話也是 episode 的一部分
    def override(episode_id, rejected, chosen, operator)          # P10
    def close(episode_id, outcome, summary)
    def relabel(episode_id, hindsight_goal)                       # 事後重訂目標
    def set_split(episode_id, split)
    def replay(episode_id) -> episode_id                          # 以指標重現性驗證
    def export(kind, filter) -> dataset                           # 自動排除 test 與機密

class KnowledgeStore:            # 框架核心：顯式層
    def context_for(state) -> (text, shown_ids)                   # P6
    def ingest(episode)          # 依驗證結果計數、升級
    def reflect(episode)         # 模型反思，提出標記與新條目（P7 守門）
    def refine()                 # 確定性去重、合併、汰除
    def log(entry_id) -> [ops]

class Predictor:                 # 框架核心：隱式層
    def train(samples) -> version
    def rank(state, candidates) -> [(action, expected_effect, confidence)]

class Evaluator:                 # 框架核心：裁判
    def run(variant, test_tasks) -> summary
    def compare(a, b) -> decision   # 決定新版預測器、權重、或知識設定能否上線
```

一個 `execute` 呼叫 **MUST** 原子地完成：套用動作、執行、驗證、計分、寫入事件與結果。中途失敗也要留下事件與失敗原因。

---

## 4. 不變式（可以寫成測試）

1. 從 episode 的初始狀態依序套用事件，得到的最終狀態 **MUST** 等於記錄中的最終狀態。
2. 對任一 test split episode，任何知識條目的證據清單 **MUST NOT** 引用它；任何訓練匯出 **MUST NOT** 包含它。
3. 對任一機密 episode，任何雲端模型呼叫 **MUST NOT** 收到它的內容；任何匯出 **MUST NOT** 包含它。
4. 任務開始後，驗證規則與領域設定的鎖定欄位 **MUST NOT** 被任何動作改變。
5. 每個知識條目的計數 **MUST** 等於它日誌中計數事件的總和；同一 episode 對同一條目的同類計數 **MUST NOT** 超過一次。
6. 狀態為「確認」的條目 **MUST** 至少有一筆來自驗證通過 episode 的證據。

---

## 5. 符合等級

| 等級 | 名稱 | 需要滿足 |
|---|---|---|
| L0 | Agent-attached | agent 透過工具操作應用；沒有結構化記錄 |
| L1 | Recorded | P1、P2：單一動作路徑、episode、可重播 |
| L2 | Judged | L1 + P3、P4、P8、P9：驗證器、分數、split、資料等級 |
| L3 | Learning | L2 + P5（顯式層）、P6、P7、P10：知識回到下一次操作，且由證據升級 |
| L4 | Multi-timescale | L3 + 隱式層與權重層，新版本由評估決定上線、可回退 |

等級 **MUST** 依序達成；跳級（例如還沒有驗證器就開始用 log 微調模型）是本規範明確反對的做法。

---

## 6. 飛輪有在轉的判定

以下四項都成立，才能說系統的飛輪在轉：

1. **有東西進來**：每週新增的已關閉 episode 數 > 0，且其中有驗證結果的比例被追蹤。
2. **有東西被學到**：至少一條知識條目的計數或狀態，因為某個 episode 而改變，並有日誌可查。
3. **學到的東西有被用到**：該條目在之後的另一個 episode 中被提供給操作者（有歸因記錄）。
4. **用了有差**：在 test split 上，有知識的設定比沒有知識的設定好，或差異被持續量測。

前三項是工程上可以立刻驗證的；第四項是論文或產品要回答的問題。

---

## 7. 反模式

| 反模式 | 為什麼不行 | 正確做法 |
|---|---|---|
| UI 直接寫資料庫 | 人的操作學不到（違反 P1） | UI 呼叫 Action API |
| 讓 agent 自評成敗 | 訊號會漂移、會被鑽漏洞（違反 P3） | 獨立驗證器 |
| 拿求解器自己的目標值當分數 | 調參數就能假裝變好（違反 P4） | 參考條件下計分 |
| 模型直接改寫知識庫 | 一次幻覺就覆蓋掉累積的經驗（違反 P7） | 只准提出增量，由程式合併 |
| 用評估集調 prompt | 裁判變成老師，分數失真（違反 P8） | test split 只用於比較 |
| 先收 log 之後再想 | log 缺動作型別、驗證與歸因，事後補不回來 | 先定 task、action、verifier，再開始收 |
| 動作粒度是按鍵或整個任務 | 太細無法學、太粗沒有決策 | 一個動作 ＝ 一個操作者會刻意做的決定 |
| 讓 agent 在任務中改規則 | 規則被放寬後「通過」毫無意義（違反 P3） | 任務開始時鎖定 |

---

## 8. 適用範圍

最適合：有便宜、可靠驗證器的領域，例如 EDA、編譯器與程式碼、數學與排程、設定與部署、資料管線。

可以用但飛輪較弱：只有延遲或人工判斷的領域，例如寫作、設計、客服。此時驗證器由人工標記或延遲結果（例如 A/B）替代，**MUST** 在飛輪設計中標註訊號強度與延遲（見 `templates/flywheel.md`）。

不適合：沒有可重複任務、或結果完全無法判斷的系統。
