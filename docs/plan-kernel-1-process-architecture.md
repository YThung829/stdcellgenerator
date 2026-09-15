# Plan 1 — 把新 kernel 的製程架構抽出來，接回立體網頁

**任務**：把 `tools/stack3d/` 這條「製程架構 → 單檔立體 HTML」的 pipeline，從 SMTCellUCSD
engine 改接到自製的 CP-SAT kernel 上。其他功能（Tab 1 開發區、Tab 2 實驗區、API、worker）
**全部維持不變**。

**前置**：這份 plan 的 Phase 1 會建立 `tools/kernel/`（共用 adapter 層）。
[Plan 2](plan-kernel-2-routing-grid-ir.md) 也依賴它。**兩份 plan 之中先動工的那一份要先做完
本份的 Phase 0 與 Phase 1**，另一份直接沿用產出。

---

## 給接手的人：可直接貼的 prompt

> 我要把這個 repo 裡的 `tools/stack3d/` 從現有的 SMTCellUCSD engine 改接到我們自製的
> CP-SAT kernel。kernel 在 `<填入路徑>`，它有自己的一套 CFET / constraint / process 架構描述。
>
> 請先讀 `docs/plan-kernel-1-process-architecture.md` 並完全照它走。重點規則：
>
> 1. **不要先改 `tools/stack3d/` 裡任何一支程式。** 先做 Phase 0 的契約盤點，把
>    `docs/kernel-contract.md` 填完，我會看過再往下。
> 2. **Phase 1 是純重構，輸出必須逐位元相同。** 你把 `tools/kernel/adapter.py` 切出來、
>    讓 stack3d 改走 adapter 之後，`python tools/stack3d/build.py` 重建出來的
>    `data/stack3d.json` 和 `smtcell-stack.html` 必須跟 commit 進去的版本 `diff` 為空。
>    這一步不准有任何「順手改善」。
> 3. **舊 engine 是黃金參考實作，不是要丟掉的東西。** `tools/kernel/adapters/smtcell.py`
>    要一直留著並保持綠燈——它是你驗證 adapter 介面設計對不對的唯一依據。
> 4. z 厚度是整個 repo 唯一不知道的東西，**永遠不要憑空發明數字**。照 `techspec.py` 的
>    per-role 表走，工程師只填順序和 role。
> 5. 每個 phase 結束都要跑驗收指令，貼出結果。失敗就停下來問，不要繞過。
>
> 環境是離線的，只能用 Python 標準函式庫（`tomllib` 可用，Python 3.11+）。

---

## 為什麼是這個形狀

現在 `tools/stack3d/` 的 5 支程式**各自**伸手進 engine 撈檔案。換 kernel 等於 5 個地方
都要改，而且沒有任何一步能單獨驗證對錯。

所以這份 plan 的核心動作只有一個：**把「從 kernel 取得事實」這件事收斂成一層 adapter**，
換 kernel 就變成寫一支 adapter，而不是改 5 支工具。

```
             今天                                    做完之後

  build.py    ─┐                          build.py    ─┐
  audit.py    ─┤                          audit.py    ─┤
  inspect_tech ┼─→ engine/ 的檔案          inspect_tech ┼─→ KernelAdapter ─→ 你的 kernel
  migrate.py  ─┤                          migrate.py  ─┤         │
  routing_ir  ─┘                          routing_ir  ─┘         └─→ smtcell（黃金參考）
```

**關鍵手法**：舊 engine 先被包成 `adapters/smtcell.py`。因為今天的輸出是已知且可重現的，
所以 adapter 介面設計得對不對，在你還沒碰新 kernel 之前就能證明——重建結果必須逐位元相同。
這是整份 plan 唯一的物理驗證支點，別放棄它。

---

## 今天的基準線（實測，2026-09-15 於 `claude/ai-chip-design-agent-q2sg6e`）

動工前先跑一次，確認你的起點跟這裡一樣：

```bash
python tools/stack3d/techspec.py --check      # exit 0 — 3 spec(s) validated
python tools/stack3d/migrate.py --check       # exit 0 — 16 mappings, 48 box pairs
python tools/routing-ir/routing_ir.py --check # exit 0 — 3 spec(s), 0 with problems
python tools/stack3d/audit.py                 # exit 0 — 36 checks, 0 failed, 3 warnings
python tools/stack3d/build.py                 # 重建後 git status 必須是乾淨的
```

最後一項最重要：**`build.py` 是決定性的**，重建出來的 `data/stack3d.json`（payload）和
`smtcell-stack.html`（708,403 bytes）跟 commit 進去的版本逐位元相同。整份 plan 的
Phase 1 就靠這條。

| 製程 | 堆疊層數 | INV_X1 結果 |
|---|---|---|
| FinFET | 16 | 90 × 144 nm，obj 1021 |
| CFET | 21 | 90 × 144 nm，obj 1034 |
| QFET | 34 | 84 × 144 nm，obj 999 |

---

## 耦合面清單：今天 stack3d 到底從 engine 拿走什麼

這張表是 Phase 0 盤點的題目。**每一列都要在新 kernel 上找到對應物，或明確判定它不存在。**

| # | 來源檔案 | 誰讀 | 抽走的事實 |
|---|---|---|---|
| 1 | `<engine>/input/layer/<lib>.json` | `build.py:Ctx.layer_json`<br>`audit.py`、`inspect_tech.py`、`routing_ir.py` | metal 層的 `layer_number`（**= LGG z 順序**）、`direction`、`pitch`、`offset`、`width`、`gds_layer`、`gds_datatype`；via 的 `lower_layer`→`upper_layer`；virtual 的 `method`；`layer_type: "gds"` 的純光罩層 |
| 2 | `<engine>/input/presets/<preset>.mk` | `build.py:read_preset`<br>`audit.py` | `CPP` / `M1P` / `M1OF` / `TECH` / `TRACK` / `HEIGHT_CONFIG` / `CONFIG_OVERRIDES` |
| 3 | `<engine>/src/cellgen/archit/<TECH>/tech.py` | `audit.py`（regex 讀）<br>`inspect_tech.py` | `placement_layer_names`、`default_placement_layer`、`pin_access_layer_names`、tier 模型（CFET 的 `stacking_config`） |
| 4 | `data/solved/<tech>/<cell>.res` | `build.py:read_objective`、`regen_gds` | 首行 `** Objective value: <float>`；繞線表（`MET/ROW/COL/NET`） |
| 5 | `data/solved/<tech>/<cell>.gdstxt` | `build.py:load_geometry` | 每個 `(layer/datatype)` 的 nm bounding box；`100/0` BOUNDARY = cell 外框 |
| 6 | `python -m src.cellgen.run`（cwd=engine） | `build.py:run_engine`（`--solve`） | 解一顆 cell，產出 `result/<cell>.res` |
| 7 | `postprocess/gds_<TECH>_SH.py` | `build.py:regen_gds`（`--gds`） | `.res` → `.gds`（需 klayout） |
| 8 | `archit/config.py` 的旗標 | `routing-ir` 的 `enabled_by` | `lisd_routing` / `lig_routing` 這類「開關繞線資源」的 config |

第 6、7 項是**可選路徑**——`data/solved/` 裡的 `.res` / `.gdstxt` 是純文字且已 commit，
所以在乾淨 checkout 上不解、不裝任何套件也能重建頁面。**新 kernel 上要保住這個性質**，
否則離線環境會卡死。

---

## Phase 0 — 契約盤點（產出 `docs/kernel-contract.md`）

**不要寫任何程式。** 這個 phase 的唯一產出是一份填好的盤點表，交給人看過再往下。

### TODO

- [ ] 0.1 讀新 kernel，回答：**製程架構是用什麼形式描述的？**（Python class / JSON / YAML / TOML / 自訂 DSL）
- [ ] 0.2 把上面「耦合面清單」8 列逐列填答，格式如下
- [ ] 0.3 找出新 kernel 的**決定性**程度：同一組輸入解兩次，結果檔是否逐位元相同？（`docs/solve-reproducibility.md` 記了舊 engine 的情況，先讀它）
- [ ] 0.4 確認離線可行性：重建頁面這條路徑需要裝什麼套件？能不能做到零相依？
- [ ] 0.5 把 `docs/kernel-contract.md` 交給人審過

### `docs/kernel-contract.md` 的格式

每一列照這個樣子填。**「沒有對應物」是合法且重要的答案**，寫下來比硬湊一個有價值：

```markdown
### 1. 繞線層表（metal / via / virtual / gds-only）

- 新 kernel 的來源：`<路徑>`
- 形式：JSON / class 屬性 / ...
- 欄位對應：
  | stack3d 需要 | 新 kernel 叫什麼 | 備註 |
  |---|---|---|
  | layer_number（z 順序） | `?` | **這是 LGG 的 z-index，不是 GDS 層號**，別搞混 |
  | direction | `?` | |
  | pitch / offset / width | `?` | |
  | gds_layer / gds_datatype | `?` | |
- z 順序怎麼決定：`<照什麼排序？>`
- 判定：□ 有直接對應 □ 要換算（換算法：___） □ 不存在（影響：___）
```

### 這個 phase 最容易做錯的地方

**把 GDS 層號當成 z 順序。** 它們是兩回事：`layer_number` 是 solver 圖上的層序，
GDS layer/datatype 是光罩編號。QFET 的 `11/1` vs `11/2` 差在 Y，`11/*` vs `511/*`
才差在 z——這種事只有真的去讀才知道，猜必錯。

**假設新 kernel 一定有「preset」這個概念。** 它可能把 CPP/M1P 放在別處，甚至算出來。
盤點表就是要把這種落差記下來，而不是讓 adapter 硬造一個假的 preset 檔。

---

## Phase 1 — 切出 adapter 層（純重構，輸出必須逐位元相同）

### 要建立的東西

```
tools/kernel/
├── __init__.py
├── adapter.py           # Protocol + dataclasses（唯一的契約定義）
├── adapters/
│   ├── __init__.py
│   ├── smtcell.py       # 舊 engine 的包裝 —— 黃金參考實作，永遠保持綠燈
│   └── <yourkernel>.py  # Phase 2 才寫
└── README.md            # 契約說明 + 怎麼加一個新 adapter
```

### 契約長什麼樣

`adapter.py` 寫成 `Protocol` + `dataclass`，不要抽象基底類別——adapter 可能在別的
repo、別的環境裡實作，結構型別比繼承好。

```python
from dataclasses import dataclass
from typing import Protocol

@dataclass(frozen=True)
class RoutingLayer:
    name: str            # "M0"
    order: int           # LGG z-index。不是 GDS 層號。
    direction: str       # "H" | "V"
    pitch: float
    offset: float
    width: float
    gds: str | None      # "13/0"；沒有幾何的層是 None

@dataclass(frozen=True)
class Via:
    name: str            # "CA"
    lower: str           # "PC"
    upper: str           # "M0"
    gds: str | None      # 共用其他層的 writer 時可能是 None（CFET 的 BCA 就是）

@dataclass(frozen=True)
class Virtual:
    name: str; lower: str; upper: str
    method: str          # "overlap" | "boundary"
    gds: str | None

@dataclass(frozen=True)
class GdsOnlyLayer:
    name: str; gds: str   # solver 看不到、writer 畫得出來的層

@dataclass(frozen=True)
class PlacementFacts:
    placement_layers: frozenset[str]
    default_placement_layer: str
    pin_access_layers: frozenset[str]
    tiers: tuple[str, ...]        # ("bot", "top")；單層製程給 ("",)
    notes: str = ""               # 例如 CFET 的 stacking_config

@dataclass(frozen=True)
class Box:
    x0: float; y0: float; x1: float; y1: float   # nm

class KernelAdapter(Protocol):
    name: str

    def technologies(self) -> list[str]: ...
    def routing_layers(self, tech: str) -> list[RoutingLayer]: ...
    def vias(self, tech: str) -> list[Via]: ...
    def virtuals(self, tech: str) -> list[Virtual]: ...
    def gds_only_layers(self, tech: str) -> list[GdsOnlyLayer]: ...
    def placement_facts(self, tech: str) -> PlacementFacts: ...
    def process_scalars(self, tech: str) -> dict:   # CPP / M1P / M1OF / TRACK / HEIGHT_CONFIG
        ...
    def routing_flags(self, tech: str) -> dict[str, bool]: ...   # lisd_routing 這類

    # --- 已解出來的結果 ---
    def objective(self, tech: str, cell: str) -> str: ...
    def geometry(self, tech: str, cell: str) -> dict[str, list[Box]]: ...  # "11/2" -> boxes
    def cell_boundary(self, tech: str, cell: str) -> Box: ...

    # --- 可選：重解（離線重建不該需要它） ---
    def can_solve(self) -> bool: ...
    def solve(self, tech: str, cell: str, out_dir) -> None: ...
```

### 設計規則（照做，不要自由發揮）

1. **adapter 只回傳事實，不做判斷。** 「這層該畫多厚」「該什麼顏色」是 `techspec.py`
   的 role 表在管，不是 adapter。adapter 吐出來的東西必須全部能在 kernel 檔案裡指得出來源。
2. **不知道就回傳 `None` 或空集合，不要猜。** 特別是 `gds`——CFET 的 `BCA` 真的沒有自己的
   `gds_layer`，硬填一個會讓立體圖把接觸畫在錯誤高度。
3. **`order` 的語意是 LGG z-index**，不是 GDS 層號，也不是檔案裡的出現順序。
   新 kernel 若用別的方式排序，在 adapter 裡換算並在 docstring 寫清楚換算依據。
4. **adapter 不碰 z 厚度。** 那是 `techspec.ROLES` 的事。

### TODO

- [ ] 1.1 建 `tools/kernel/`，寫 `adapter.py`（Protocol + dataclasses，含 docstring）
- [ ] 1.2 寫 `adapters/smtcell.py`：把今天散在 `build.py:Ctx` / `audit.py` / `inspect_tech.py` / `routing_ir.py` 的 engine 讀取邏輯搬進來。**行為完全不變，只是換地方住**
- [ ] 1.3 `build.py` 改走 adapter（`Ctx` 保留，內部改呼叫 adapter）
- [ ] 1.4 `audit.py` 改走 adapter —— 特別是把讀 `tech.py` 的那段 regex 換成 `placement_facts()`
- [ ] 1.5 `inspect_tech.py` 改走 adapter
- [ ] 1.6 加 `--kernel NAME` 參數（預設 `smtcell`），沿用現有 `--engine` / `$STACK3D_ENGINE` 的可移植性慣例
- [ ] 1.7 跑驗收

### Phase 1 驗收（硬門檻，不准放水）

```bash
python tools/stack3d/build.py
git diff --exit-code tools/stack3d/data/stack3d.json tools/stack3d/smtcell-stack.html
#   ↑ 必須 exit 0。有任何一個 byte 不同就是重構改到行為了，回去找。

python tools/stack3d/audit.py                 # 仍是 36 checks, 0 failed, 3 warnings
python tools/stack3d/techspec.py --check      # 仍是 3 spec(s) validated
python tools/stack3d/migrate.py --check       # 仍是 16 mappings
python tools/routing-ir/routing_ir.py --check # 仍是 0 with problems
```

**這一步做完就 commit。** 它跟新 kernel 無關，是一個獨立有價值的重構；後面搞砸了可以退回這裡。

---

## Phase 2 — 寫新 kernel 的 adapter

### TODO

- [ ] 2.1 照 Phase 0 的盤點表寫 `tools/kernel/adapters/<yourkernel>.py`
- [ ] 2.2 每個方法的 docstring 寫明「這個事實從 kernel 的哪個檔案的哪個欄位來」
- [ ] 2.3 盤點表判定為「不存在」的項目，**明確 raise 或回傳空**，並在 README 記一筆
- [ ] 2.4 加一支 `tools/kernel/selftest.py`：對任一 adapter 檢查內部一致性（不比對數值，只檢查結構）
- [ ] 2.5 用新 kernel 解一顆 `INV_X1`（或等價的最小 cell），把 `.res` / `.gdstxt` 存進 `data/solved/<tech>/`

### `selftest.py` 該檢查什麼

這是新 kernel 上**唯一能自動抓錯**的東西（沒有黃金檔可比），所以要寫紮實：

- 每個 via 的 `lower` / `upper` 都在 `routing_layers()` 的名單裡
- `order` 沒有重複、沒有跳號到不合理的程度
- `default_placement_layer ∈ placement_layers`
- 每個 `gds` 字串都是 `"<int>/<int>"` 格式
- `geometry()` 吐出來的每個 key，都能在 routing layers 或 gds-only layers 裡找到宣告
- 反向：**有幾何、但沒有任何層宣告它** —— 這是最容易做出誤導立體圖的失誤，一定要報

### 陷阱

**不要為了讓 selftest 過而修改 adapter 的回傳值。** selftest 報錯通常代表你對 kernel
的理解錯了，或 kernel 真的有個沒人發現的不一致（舊 engine 就被這樣抓到過一次：CFET
的堆疊表漏了 `21/0 V1`，因為那顆 INV 沒繞到 M2 所以一直沒被發現）。先查清楚再動手。

---

## Phase 3 — 產生製程描述表 `techs/*.toml`

這是**製程工程師填得起來**的那份表，格式已經定好了（`stack3d/tech@1`），不要改格式。

### TODO

- [ ] 3.1 `python tools/stack3d/inspect_tech.py --name <TECH> --kernel <yourkernel>` 把事實挖出來
- [ ] 3.2 複製 `techs/_TEMPLATE.toml`，由下而上填層與 role
- [ ] 3.3 `python tools/stack3d/techspec.py --check` 到全綠
- [ ] 3.4 `python tools/stack3d/techspec.py --show <TECH>` 人眼看一次堆疊表，確認 tier 關係合理
- [ ] 3.5 有多個架構就重複 3.1–3.4

### 規則

擺放只有四種寫法，涵蓋現有三個架構的全部情況——**不要發明第五種**：

| 寫法 | 意思 |
|---|---|
| 什麼都不寫 | 接在上一層正上方（BEOL 幾乎都是這樣） |
| `gap = 26` | 往上空 26nm 再開始（tier 之間的隔離） |
| `align = "FIN"` | 跟 FIN 同高度起算；再加 `offset` 就是往上偏移 |
| `span = ["A","B"]` | 不佔自己的高度，從 A 的底貫穿到 B 的頂（CFET 的 gate） |

**背面 tier 不需要 mirror 旗標。** 一個接觸往下走的背面 tier，就是把它的 interconnect
寫在它的 diffusion 之前。QFET 就是這樣表達的，已驗證過。

**永遠不要填 z 座標。** 工程師只講順序和 role，z 由 `techspec.py` 從 per-role 厚度表算。
這是刻意的：厚度是整個 repo 唯一真的不知道的東西，要人憑空發明只會做出假的精確。

---

## Phase 4 — 重新接線 `audit.py`

`audit.py` 是這個工具的物理驗證引擎：逐項比對立體圖宣稱的每件事跟 kernel 的來源檔案。
換 kernel 之後它必須繼續有效，否則整個工具就退化成「畫得好看但沒人知道對不對」。

### TODO

- [ ] 4.1 確認 36 項檢查在新 kernel 上逐項還成不成立，不成立的**改成對新 kernel 有意義的檢查**，不要直接刪
- [ ] 4.2 「z 厚度是示意值」這條 warning **必須保留**
- [ ] 4.3 `audit.py --kernel <yourkernel>` 跑到 0 failed
- [ ] 4.4 把檢查項目數與結果記進 `docs/kernel-contract.md`

### 哪些檢查一定要留

| 檢查 | 為什麼不能刪 |
|---|---|
| 畫得出幾何、但堆疊表沒列的層 | 最容易做出誤導圖的失誤 |
| 堆疊表宣告、但 kernel 沒有的層 | 反向的走鐘 |
| metal 的 z 順序符合 `order` 排序 | 這是「順序是推導出來的」這個宣稱的唯一依據 |
| 每個 via 真的夾在它宣告的兩層之間 | via 畫錯高度看不出來 |
| 註解裡引用的 pitch/offset/direction 與來源一致 | 說明文字最容易腐爛 |
| z 厚度是示意值的 warning | 對外說明的誠實線 |

---

## Phase 5 — 製程遷移 IR（可選）

只有在你要做「舊製程 → 新製程」的折疊動畫時才需要。格式在
`tools/stack3d/migrations/finfet_to_cfet.json`。

### TODO

- [ ] 5.1 判斷需不需要。不需要就在 README 寫一句，跳過
- [ ] 5.2 要做的話，照既有 schema 加一個 JSON，`build.py` 會自動撿起來
- [ ] 5.3 兩端製程都要在 `TECH_ORDER` 裡（來自各 spec 的 `order` 欄位）
- [ ] 5.4 `python tools/stack3d/migrate.py --check` 綠燈

IR 要記兩層資訊，這個區分是重點：**光罩層對應**（GDS 上看得到的）與**模型層變化**
（solver 拿到但不產生任何幾何的）。後者畫不出東西，但對理解製程差異最關鍵。

---

## Phase 6 — 文件與 skill

### TODO

- [ ] 6.1 更新 `tools/stack3d/README.md`：三製程對照表換成新 kernel 的架構
- [ ] 6.2 更新 `.claude/skills/stack3d-onboard-tech/SKILL.md`：它現在寫死「讀 `tech.py`」，要改成「透過 adapter」
- [ ] 6.3 更新 `.claude/skills/stack3d-onboard-tech/references/reading-an-architecture.md`
- [ ] 6.4 `tools/kernel/README.md` 寫清楚怎麼再加一個 adapter
- [ ] 6.5 「哪裡是真的、哪裡是補的」那張表要重寫成新 kernel 的實情

---

## 總驗收

```bash
# 結構
python tools/kernel/selftest.py --kernel smtcell        # 黃金參考仍綠
python tools/kernel/selftest.py --kernel <yourkernel>

# 舊 engine 那條路完全沒被弄壞
python tools/stack3d/build.py --kernel smtcell
git diff --exit-code tools/stack3d/data/stack3d.json tools/stack3d/smtcell-stack.html

# 新 kernel 那條路
python tools/stack3d/techspec.py --check
python tools/stack3d/audit.py --kernel <yourkernel>     # 0 failed
python tools/stack3d/build.py --kernel <yourkernel>
#   → 開 smtcell-stack.html，人眼確認 tier 關係、via 高度、cell 外框

# 其他功能沒被動到
cd engine && python -m pytest tests/ -q                 # 68 passed
cd services/api && python -m pytest tests/ -q           # 95 passed
cd services/worker && python -m pytest tests/ -q        # 18 passed
```

**離線驗證**（這個 repo 的硬需求）：在斷網環境下，乾淨 checkout + 不裝任何套件，
`python tools/stack3d/build.py` 必須成功。做法是把 `.res` / `.gdstxt` commit 進
`data/solved/`，重建路徑不碰二進位、不碰 kernel 的相依套件。

---

## 明確不要做的事

- ❌ **不要改 `build.py` 的主流程。** 如果你發現自己在改它，多半是找錯擴充點了。
- ❌ **不要為了讓新 kernel 塞得進去而放寬 `stack3d/tech@1` 格式。** 格式已驗證過表達力足夠
  （三個架構 export 再 compile 回去，逐層逐 z 完全相同）。真的不夠時，先寫一段說明為什麼，再改。
- ❌ **不要刪掉 `adapters/smtcell.py`。** 沒有它你就失去唯一的黃金參考。
- ❌ **不要憑空發明 z 厚度、pitch、或 GDS 層號。**
- ❌ **不要在這份任務裡順手改 engine / API / worker 的行為。** 其他功能維持不變是硬需求。

---

## 風險

| 風險 | 徵兆 | 對策 |
|---|---|---|
| 新 kernel 沒有「層表」這種集中式描述，事實散在程式碼裡 | Phase 0 挖不出第 1 列 | adapter 裡明確寫死一張表並標注來源行號；醜但誠實，比 regex 猜穩 |
| 新 kernel 的 z 順序不是單一整數可表達（多 tier 交錯） | `order` 撞號 | `order` 改成 tuple；`adapter.py` 是唯一要改的地方，這就是切 adapter 的價值 |
| 新 kernel 不產生 GDS | `geometry()` 無從實作 | 立體圖退化成只有堆疊表、沒有真實多邊形。**要在頁面上講明**，不要畫假的盒子 |
| 解一顆 cell 要數小時 | Phase 2.5 卡住 | 挑最小的 cell；`data/solved/` 的意義就是只解一次 |
