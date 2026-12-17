# algebra/coverage.md

(Human notes go above the generated block.)

<!-- auto:start (regenerated; edit outside this block) -->
# 積木覆蓋率實驗

> **問題：** 把 engine 現有的 built-in constraint 全部改寫成代數形式，需要多少 primitive？
>
> **答案：** 代數該負責的 36 條裡，**20 條（56%）現在就組得出來**；其餘 16 條被 **6 個 primitive** 擋住。補完這 6 個，覆蓋率到 100%。

這是 [`docs/agent-native/01-system-analysis.md`](../../docs/agent-native/01-system-analysis.md) §2.2 提到的前置實驗，用來把「primitive 清單」這個待決問題從憑感覺變成有數據。

```bash
python tools/constraint-algebra/coverage.py            # 摘要
python tools/constraint-algebra/coverage.py --verify   # 對照原始碼，確認沒漏沒多
python tools/constraint-algebra/coverage.py --list needs_primitive
```

## 結果

| 分類 | 數量 | 占比 |
|---|---:|---:|
| **可組合**（不必寫 code） | 20 | 40% |
| **需補 primitive** | 16 | 32% |
| 模型骨架（設計上不進代數） | 9 | 18% |
| 非 constraint（建變數／剪域／目標界） | 5 | 10% |
| | **50** | |

**覆蓋率 = 20 / 36 = 56%**（分母是代數該負責的範圍，見下）

## 三個發現

### 一、原提案漏了 reification，這是最大的缺口

`iff` 一個就擋住 7 條 —— 比其他五個加起來還多。

系統分析 §2.2 原本只提了 `implies(A,B)`。但 engine 大量使用**雙條件** reification：`sharing 變數 ⟺ 幾何條件成立`（`pairwise_*_sharing`、`bind_*_to_columns`、`top_layer_net_usage`）。單向蘊含表達不了，因為 solver 需要兩個方向才能從變數反推幾何。

這是這個實驗最有價值的產出：**代數的核心不只是「選集合 + 下關係」，還要能把一個關係具名成變數**，之後的 constraint 才能引用它。

### 二、28% 的 built-in 根本不該進代數

- **模型骨架（9 條，18%）** —— 流量守恆、arc/edge 連結、樹結構、source/terminal 唯一性。這些定義了「一條繞線長什麼樣」。沒有人會想逐案開關它們，也沒有人會想組合它們。
- **非 constraint（5 條，10%）** —— 建幾何變數、剪座標定義域（`routing_localization`）、收緊目標函數下界（`cfet_hpwl_via_cost_tightening`）。這些是 presolve 與目標函數的事。

**所以代數不必是通用的。** 它只要覆蓋「規則層」。這讓 primitive 數量可以壓得很小 —— 如果當初把 50 條全當目標，一定會做出一個臃腫又難驗證的東西。

### 三、整套代數只要 16 個 primitive

| | 數量 | 內容 |
|---|---:|---|
| 已用到 | 10 | `count` `per` `implies` `edges` `cols` `vias` `nodes` `aligned` `exclusive` `spacing` |
| 要新增 | 6 | `iff` `segment_end` `run_length` `lex_leq` `sliding_window` `entry_point` |

`count` 與 `per` 出現在幾乎每一條（18 / 16 次）—— 「**對每個 X，數某個集合，設上下限**」這一個句型就吃掉了一半的規則。

## 要補的 6 個 primitive

| primitive | 擋住 | 為什麼需要 |
|---|---:|---|
| `iff` | 7 | 雙條件 reification；把關係具名成變數供後續引用 |
| `segment_end` | 4 | 選出線段端點。EOL 與 pin extension 都要 |
| `run_length` | 3 | 連續線段**長度**下限（MAR）。`count` 數個數，數不了長度 |
| `lex_leq` | 2 | 擺放序列的字典序比較，用於對稱破除 |
| `sliding_window` | 1 | 「連續 X 欄上成立」的滑動視窗 |
| `entry_point` | 1 | net 從哪個節點進入 pin 的語意 |

### 分階段：先做哪三個

一條 constraint 要**所有**需求都滿足才解鎖，所以不能直接把上表的計次相加（有的需要兩個 primitive，會被重複計）。實際的邊際效益由 `--roadmap` 算出來：

```
起點：20/36 = 56%
  +1 個  iff                                        解鎖  6 條 ->  72%
  +2 個  iff, segment_end                           解鎖  9 條 ->  81%
  +3 個  iff, run_length, segment_end               解鎖 12 條 ->  89%
  +4 個  iff, lex_leq, run_length, segment_end      解鎖 14 條 ->  94%
  +6 個  （全部）                                    解鎖 16 條 -> 100%
```

**建議先做 `iff` + `segment_end` + `run_length`：三個換到 89%。** 剩下三個邊際效益遞減（各只解鎖 1～2 條），可以等真的遇到再補 —— 這正好也是「補積木」流程的第一批練習題。

## 方法與可信度

- 來源是三個架構 `archit/*/main.py` 的 `apply()` 呼叫點，去重後 50 條。`--verify` 會重抓原始碼比對，確認分類沒漏沒多（目前 MATCH）。
- 分類是**逐一讀函式本體與 docstring** 判斷的，不是靠名稱猜。每筆都附代數式（可組合者）或缺的 primitive 名稱（組不出來者），寫在 `coverage.json`，可逐條覆核推翻。
- ⚠️ `uses` 欄是手標的，僅供參考，不保證窮盡。**結論的三個數字（56%、6 個 primitive、28% 不進代數）只依賴 `tier` 與 `needs` 兩欄**，不依賴 `uses`。
- 這是**紙上改寫**，不是真的把 50 條都實作成代數再跑通。所以它能回答「要多少 primitive」，不能保證「實作起來沒有別的坑」。
<!-- auto:end -->
