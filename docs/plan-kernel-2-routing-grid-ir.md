# Plan 2 — 把新 kernel 的繞線格子點抽成可填寫的 interface

**任務**：把 `tools/routing-ir/` 這份「繞線視角的製程描述」，從 SMTCellUCSD engine 改接到
自製的 CP-SAT kernel 上，讓製程工程師**用填的**就能把一套新製程交給 router / solver。
其他功能全部維持不變。

**前置**：本份依賴 [Plan 1](plan-kernel-1-process-architecture.md) 的 **Phase 0（契約盤點）**
與 **Phase 1（`tools/kernel/` adapter 層）**。先做完那兩個 phase 再回來。

---

## 給接手的人：可直接貼的 prompt

> 我要把 `tools/routing-ir/` 從現有的 SMTCellUCSD engine 改接到我們自製的 CP-SAT kernel。
> kernel 在 `<填入路徑>`。目標是讓製程工程師填一份表，就能把新製程交給 solver，
> 而且那份表要能被機器驗證、不會跟 kernel 走鐘。
>
> 請先確認 `docs/plan-kernel-1-process-architecture.md` 的 Phase 0 和 Phase 1 已經做完
> （`tools/kernel/adapter.py` 存在且 `selftest` 綠燈）。然後讀
> `docs/plan-kernel-2-routing-grid-ir.md` 並完全照它走。重點規則：
>
> 1. **這份 IR 的價值在於它是 kernel 的一個「視角」，不是另一份會各自演化的平行文件。**
>    `--check` 必須拿 spec 裡每一個 pitch / offset / direction / width / via 鏈去對
>    kernel 的真實來源，對不上就 exit 非零。這條不准妥協——沒有它，這份表三個月後就是廢紙。
> 2. **`in_graph` 是整份 IR 最重要的欄位。** 不是每一層都是繞線圖上的層。
>    在動任何格式之前先把 `tools/routing-ir/README.md` 的「為什麼 MD 不是圖層」讀完。
> 3. **Phase 1 是純重構，輸出必須逐位元相同。**
> 4. **凡是要填表的人「必須發明」的欄位，都是 schema 的缺陷。** 讓他們講他們知道的
>    （順序、角色、關係），其餘由程式推導。
> 5. 每個 phase 結束跑驗收指令並貼出結果。失敗就停下來問。
>
> 環境離線，只能用 Python 標準函式庫。

---

## 為什麼這份 IR 存在

繞線只需要知道製程的一小部分。實體設計上把製程抽象成大約六類東西——
**OD · POLY · MD · VIA · M0 · M1**——加上每一類坐在什麼格點上，這就是繞線視角的全部。

| | 完整光罩疊構<br>`tools/stack3d/techs/*.toml` | 繞線視角<br>`tools/routing-ir/specs/*.json` |
|---|---|---|
| FinFET | 16 層 | **7 層**（4 個在繞線圖上） |
| CFET | 21 層 | **10 層**（5 個在圖上） |
| QFET | 34 層 | **12 層**（8 個在圖上） |
| 給誰看 | 畫立體圖 | **給 router / solver** |
| 含 well / implant / fin / cut | 是 | 否 —— 跟繞線無關 |

Plan 1 那份是「看懂」，這份是「拿來算」。換 kernel 時這份更關鍵，因為它是
**新製程進入 solver 的入口**。

---

## 今天的基準線

```bash
python tools/routing-ir/routing_ir.py --check    # exit 0 — 3 spec(s), 0 with problems
python tools/routing-ir/routing_ir.py --show CFET
python tools/routing-ir/routing_ir.py --derive FinFET
```

三份 spec（`finfet.json` / `cfet.json` / `qfet.json`）都 commit 在 `specs/`，
schema 是 `routing-ir@1`。

---

## 這份 IR 的結構（不要重新發明）

```jsonc
{
  "schema": "routing-ir@1",
  "name": "CFET",
  "summary": "兩層垂直堆疊。P/N 靠 tier 分開，上下共用同一塊平面面積。",
  "source": { "layer_json": "PROBE3_CFET_2F_4T_4530OF0.json", "preset": "CFET_4T_SH" },
  "tiers":  [ { "id": "bot", "devices": ["nmos"] }, { "id": "top", "devices": ["pmos"] } ],
  "layers": [ /* 見下 */ ],
  "connect":   [ { "lower": "BPC", "upper": "M0", "via": "BCA", "gds": null } ],
  "shortcuts": [ /* 圖上的虛擬邊，沒有光罩 */ ],
  "pins":  { "access": ["BPC", "M0"], "io": ["M0"] },
  "grid":  {}
}
```

### 最關鍵的一個欄位：`in_graph`

```jsonc
{ "id": "M0",   "class": "metal", "in_graph": true,
  "direction": "H", "pitch": 24, "offset": 0, "width": 14 }

{ "id": "MD_N", "class": "md", "in_graph": false,
  "access_via": "BPC", "enabled_by": "lisd_routing" }
```

- **`in_graph: true`** —— 圖上有節點，一條繞線就是穿過這些節點的路徑。
  **poly 和所有 metal 屬於這類**，必須給 direction / pitch / offset / width，
  因為那就是 router 用的軌道格點。
- **`in_graph: false`** —— 這層有幾何，但圖上沒有它。**od 和 md 屬於這類。**
  改寫 `access_via`（router 透過哪個圖層碰到它）和 `enabled_by`（哪個 config 旗標開關這條路）。

**為什麼這個欄位必須存在**：如果 IR 只是把六類東西平鋪成一張清單，會暗示 MD 跟 M0 一樣
可以沿著繞——填表的製程工程師就會合理地想給它一個 track pitch，然後整份表就錯了。
在舊 engine 上查證過：「在 MD 上繞線」實際被模型化成**允許 `poly ↔ M0` 的 via 落在
source/drain 欄上**，而不是一個獨立的繞線層。

> **Phase 0 必答**：新 kernel 是不是也這樣模型化 MD？如果它真的把 MD 當成圖層，
> 那 `in_graph` 對它的答案就變成 `true`——**這是事實差異，不是格式問題**，照實填。

### 六個 class

| class | 在圖上 | 意思 |
|---|---|---|
| `od` | 否 | 擴散區。router 只需要知道位置，不會沿著它繞。 |
| `poly` | **是** | 閘極，同時是放置層。垂直，走 CPP 格點。 |
| `md` | 否 | 區域互連。`contacts` 分接 `source_drain` 還是接 `gate`。 |
| `metal` | **是** | 真正的繞線層。M0 / M1 / BM0 / H0 都是這類。 |
| `via` | 是 | 連接兩層——寫在 `connect` 區段。 |
| `virtual` | 是 | 圖上的捷徑、沒有光罩——寫在 `shortcuts` 區段。 |

`class` 只講**語意角色**；層在 `layers` 陣列裡的位置給堆疊順序。所以 QFET 的
`BM0` / `H0` / `M0` 都是 `metal`，不需要為「背面金屬」「層間金屬」各發明一個 class。

### 已經設計進去的擴充規則

換 kernel 時這五條是你的朋友，**先用它們，不要急著改 schema**：

1. **`schema` 帶主版本號。** 讀取端遇到不認得的主版本必須拒絕；次版本的新增是附加式的。
2. **任何 `x_` 開頭的鍵是廠商自訂欄位。** 讀取端保留但忽略。要加東西先放這裡。
3. **不認得的 `class` 是警告不是錯誤**，退化成「不透明幾何」處理。
4. **`tiers` 是任意長度的清單。** 沒有任何地方假設只有一層或兩層。
5. 除了 `name` / `schema` / `layers`，**每個區段都是選填**，且有記錄在案的預設值。

---

## Phase 0 — 繞線視角的契約盤點

延續 Plan 1 產出的 `docs/kernel-contract.md`，加一節 `## 繞線視角`。

### TODO

- [ ] 0.1 新 kernel 的繞線圖（LGG 的對應物）叫什麼？節點建在哪些層上？
- [ ] 0.2 軌道格點怎麼描述？找出 direction / pitch / offset / width 的對應欄位
- [ ] 0.3 **MD 在新 kernel 裡是不是圖層？** （決定 `in_graph` 的答案）
- [ ] 0.4 via 的宣告在哪？有沒有「共用同一個 writer 所以沒有自己 gds」的情況？
- [ ] 0.5 有沒有虛擬邊（圖上的捷徑、沒有光罩）？method 有幾種？代價怎麼算？
- [ ] 0.6 哪些 config 旗標會開關繞線資源？（舊 engine 是 `lisd_routing` / `lig_routing`）
- [ ] 0.7 新 kernel 的 **constraint 架構**有沒有東西是繞線視角必須表達、但現有 schema 沒有的？
- [ ] 0.8 交人審過

### 0.7 怎麼判斷（重要）

你提到新 kernel「有一套針對 CFET 和 constraint、process 開發的架構」。判準是：

> **這件事會不會改變 router 對「哪裡可以走、走了要付多少代價」的答案？**

- 會 → 屬於繞線視角，要能填。**先試 `x_` 自訂欄位**，真的不夠再提 schema v2。
- 不會（例如純粹影響 placement 或 objective 權重） → **不屬於這份 IR**，別塞進來。
  這份表的價值就在它小。

---

## Phase 1 — 改走 adapter（純重構，輸出逐位元相同）

`routing_ir.py` 現在直接讀 `<engine>/input/layer/<lib>.json`（`cross_check` 和 `derive`
兩個函式）。改成走 Plan 1 建好的 `tools/kernel/adapter.py`。

### TODO

- [ ] 1.1 `cross_check()` 改成從 `adapter.routing_layers()` / `vias()` / `virtuals()` 取事實
- [ ] 1.2 `derive()` 同樣改走 adapter
- [ ] 1.3 `source` 欄位一般化：現在是 `{"layer_json": ..., "preset": ...}`，改成
      `{"kernel": "smtcell", "tech": "CFET", "ref": {...}}`，`ref` 內容由 adapter 自己定義
- [ ] 1.4 加 `--kernel NAME` 參數（預設 `smtcell`）
- [ ] 1.5 **舊 spec 檔的相容**：`routing-ir@1` 的舊 `source` 形狀要繼續讀得動（讀取端相容，不要逼人改檔）
- [ ] 1.6 跑驗收

### Phase 1 驗收

```bash
python tools/routing-ir/routing_ir.py --check
#   → 仍是 3 spec(s), 0 with problems

python tools/routing-ir/routing_ir.py --derive FinFET > /tmp/d.json
diff /tmp/d.json <(git show HEAD:tools/routing-ir/specs/finfet.json)
#   → derive 的輸出本來就不等於手填後的 spec（od/md 是人加的），
#     但「圖上的層」那部分必須逐欄相同

python tools/stack3d/audit.py                     # 沒被波及
python tools/kernel/selftest.py --kernel smtcell  # 沒被波及
```

**做完就 commit。**

---

## Phase 2 — `--check` 接到新 kernel（這份 plan 的核心）

沒有這一步，這份 IR 就只是一份會腐爛的文件。

### TODO

- [ ] 2.1 `--check` 對新 kernel 逐欄比對：每一個 `pitch` / `offset` / `direction` / `width`
- [ ] 2.2 via 鏈雙向比對：**spec 少列了 kernel 宣告的 via** 要報，**spec 多列了 kernel 沒有的** 也要報
- [ ] 2.3 虛擬邊的 `method` 與代價比對
- [ ] 2.4 `in_graph: true` 的層必須在 kernel 的繞線圖上真的有節點——**這條最容易漏，也最要命**
- [ ] 2.5 `enabled_by` 指到的旗標必須是 kernel 真的認得的 config 鍵
- [ ] 2.6 錯誤訊息用工程師的詞彙，指名哪個 spec、哪一層、哪個欄位、兩邊各是什麼

### 錯誤訊息長這樣（照抄這個風格）

```
FAIL  QFET: M1.pitch is 30 here but 42.0 in <kernel 的來源>
FAIL  QFET: H1.direction is 'H' here but 'V' in <kernel 的來源>
FAIL  QFET: kernel declares via MIV2 H0->H1 that this spec does not list
FAIL  MYCFET: MD_N has in_graph:true but the kernel's routing graph has no
      nodes on that layer. If reaching it is modelled as a via onto another
      layer, set in_graph:false and name that layer in access_via.
```

最後那則示範了這份 IR 的態度：**不只說錯了，還說該怎麼改。**填表的是製程工程師，
不是寫這支程式的人。

---

## Phase 3 — `--derive`：從新 kernel 反推草稿

### TODO

- [ ] 3.1 `--derive <TECH> --kernel <yourkernel>` 產出草稿
- [ ] 3.2 確認它**只**產出圖上的層（poly + metal + via + virtual）
- [ ] 3.3 stderr 明確提醒：od / md 沒有產出，要人補
- [ ] 3.4 產出的草稿直接餵 `--check`，應該只剩「缺 od/md」這類可預期的落差

### 為什麼 `--derive` 不該產出 od / md

因為在舊 engine 裡它們根本不在 layer JSON 中——solver 從頭到尾看不到 `ACTIVE` 和 `LISD`。
**那正好是需要人判斷的部分**，程式猜一個出來只會做出看起來完整、其實沒有根據的表。

> 新 kernel 如果真的有 od / md 的宣告，那就讓 `--derive` 也產出它們，
> 並把這個差異記進 `docs/kernel-contract.md`。

---

## Phase 4 — 填一份新製程的 spec（驗證「人填得起來」）

這是整份任務的真正驗收：**找一個沒寫過這支程式的人，讓他填一份表。**

### TODO

- [ ] 4.1 更新 `specs/_TEMPLATE.json`：填寫說明、class 一覽、一個能直接通過驗證的範例
- [ ] 4.2 對新 kernel 的每個架構各填一份 spec
- [ ] 4.3 `--check` 全綠
- [ ] 4.4 **找一個沒碰過這支程式的人試填一次**，記錄他卡在哪
- [ ] 4.5 他卡住的每一個地方，都當成 schema 或錯誤訊息的缺陷來修——**不是當成他不懂**

### 4.4 的判準

> **凡是填表的人「必須發明」一個數字才能讓表通過驗證的欄位，都是 schema 的缺陷。**

它會產生看起來很篤定、其實沒有根據的數值，而且下游沒有任何人分得出哪些欄位是真的知道、
哪些是為了讓表過關填進去的。修法永遠一樣：**讓他講他知道的，其餘由程式推導。**

（同樣的原則在 Plan 1 的 z 厚度上已經用過一次：工程師只填順序和 role，z 由程式算。）

---

## Phase 5 — `--emit`：反過來產生 kernel 的設定檔

這是「IR 成為上游」的第一步，也是最有長期價值的一段：填完表 → 直接產生新 kernel 吃得下的
繞線設定，不需要人手動翻譯。

### TODO

- [ ] 5.1 `--emit <TECH> --kernel <yourkernel>` 產生新 kernel 的繞線層設定
- [ ] 5.2 產生的部分限定在 **metal / via / virtual**
- [ ] 5.3 **stderr 明講缺什麼**：well / implant / fin / cut 這類 `gds`-only 層依定義不在繞線視角裡，要另外補
- [ ] 5.4 往返測試：`--emit` 出來的設定丟回 kernel → 再 `--derive` 回來 → 跟原 spec 的圖上層逐欄相同
- [ ] 5.5 用 emit 出來的設定實際解一顆 cell，確認 solver 吃得下

### 5.3 為什麼要特別講

`--emit` 最危險的失敗模式是**給人一個看起來完整、其實不完整的檔案**。寧可在 stderr 大聲
說「這份缺 X、Y、Z，你要自己補」，也不要讓人以為可以直接拿去跑。

### 5.4 為什麼要做往返測試

這是這條路徑唯一的物理驗證。`--emit` 和 `--derive` 是互為反函式的一對，往返不變就證明
兩邊對同一份事實的理解一致；不一致的話，差在哪一欄會直接指出是誰理解錯了。

---

## Phase 6 — 文件與 skill

### TODO

- [ ] 6.1 更新 `tools/routing-ir/README.md`：層數對照表換成新 kernel 的架構
- [ ] 6.2 「為什麼 MD 不是圖層」那節照新 kernel 的事實重寫（**如果事實變了，結論就要跟著變**）
- [ ] 6.3 「跟其他兩個 IR 的關係」那張表加上 `tools/kernel/adapter.py`
- [ ] 6.4 `.claude/skills/domain-handover-ir/` 的 worked example 若引用了舊 engine 的細節，一併更新
- [ ] 6.5 在 `docs/kernel-contract.md` 收尾：記下三份描述（繞線視角 / 光罩疊構 / 遷移）各自對到新 kernel 的哪裡

### 三份製程描述的分工（維持不變）

| 檔案 | 描述什麼 | 給誰 |
|---|---|---|
| `tools/routing-ir/specs/*.json` | **繞線需要知道的最小集合** | router / solver |
| `tools/stack3d/techs/*.toml` | 完整光罩疊構與 z 模型 | 立體圖 |
| `tools/stack3d/migrations/*.json` | 兩個製程之間的層對應 | 遷移動畫 |

三份都可以被機器驗證，也都由製程工程師填得起來。長遠來看繞線視角這份會成為上游
（`--emit` 已經是那個方向的第一步）。

---

## 總驗收

```bash
# 舊路徑沒壞
python tools/routing-ir/routing_ir.py --check --kernel smtcell   # 3 spec(s), 0 problems
git diff --exit-code tools/routing-ir/specs/

# 新路徑
python tools/routing-ir/routing_ir.py --check  --kernel <yourkernel>   # 0 problems
python tools/routing-ir/routing_ir.py --show   <TECH> --kernel <yourkernel>
python tools/routing-ir/routing_ir.py --derive <TECH> --kernel <yourkernel>
python tools/routing-ir/routing_ir.py --emit   <TECH> --kernel <yourkernel>

# 往返
#   emit → kernel → derive → 與原 spec 的圖上層逐欄相同

# 端到端：用 emit 出來的設定解一顆 cell
#   → 解得出來，且 .res 的繞線表只用到 spec 裡 in_graph:true 的層

# 其他功能沒被動到
cd engine && python -m pytest tests/ -q          # 68 passed
cd services/api && python -m pytest tests/ -q    # 95 passed
cd services/worker && python -m pytest tests/ -q # 18 passed
```

---

## 明確不要做的事

- ❌ **不要拿掉 `--check` 的交叉驗證。** 沒有它，這份 IR 就退化成一份平行文件，
  三個月後跟 kernel 走鐘且沒人發現。
- ❌ **不要因為新 kernel 多一個概念就急著發 schema v2。** 先用 `x_` 自訂欄位。
- ❌ **不要讓 `--emit` 產生看起來完整、其實不完整的檔案。**
- ❌ **不要把不影響繞線的東西塞進這份 IR。** 它的價值在小。
- ❌ **不要為了讓 `--check` 過而改 spec 的數值。** `--check` 報錯代表 spec 跟 kernel
  不一致，要查清楚是誰錯，而不是把 spec 改成 kernel 的樣子了事。
- ❌ **不要在這份任務裡順手改 engine / API / worker 的行為。**

---

## 風險

| 風險 | 徵兆 | 對策 |
|---|---|---|
| 新 kernel 沒有集中的繞線層宣告 | Phase 0 的 0.1 / 0.2 挖不出來 | adapter 裡寫死一張表並標注來源行號，`--check` 照樣能運作 |
| 新 kernel 的 MD 真的是圖層 | 0.3 的答案是 yes | **照實填 `in_graph: true`**，並把 README 那節改寫。事實變了結論就要變 |
| constraint 架構表達不進現有 schema | 0.7 卡住 | 先 `x_` 欄位撐住，收集三個以上真實案例再談 v2 |
| 往返測試對不起來 | Phase 5.4 紅燈 | 這是好消息不是壞消息——它精確指出 emit / derive 哪一邊理解錯了 |
| 填表的人卡住 | Phase 4.4 | 當成 schema 缺陷修，不要寫一份更長的說明書繞過去 |
