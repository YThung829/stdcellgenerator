# algebra/README.md

(Human notes go above the generated block.)

<!-- auto:start (regenerated; edit outside this block) -->
# constraint algebra — constraint 當資料，不當 code

一條 constraint 寫成**資料**，而不是 Python 函式：

```
statement ::= per(bindings) -> assert(relation)   [hard | soft(weight)]
```

```json
{
  "schema": "smtcell/constraint-algebra@1",
  "id": "prohibit_left_boundary",
  "stage": "pre_routing",
  "tech": ["FinFET", "CFET", "QFET"],
  "statements": [
    {"assert": {"count": {"of": {"edges": {"col": 0, "match": "touch"}},
                          "op": "==", "k": 0}}}
  ]
}
```

## 為什麼要這樣

現在的 `@constraint` plugin 是**不透明的 Python 函式**。能掛載，但回答不了四個問題：

| 問題 | Python 函式 | 代數 |
|---|---|---|
| 這條跟已有的是不是同一件事？ | ✗ | ✓ canonical form |
| 它合法嗎？ | 只能等跑到才知道 | ✓ 毫秒級靜態驗證 |
| agent 現在可以合法做哪些動作？ | ✗ | ✓ 組合可枚舉（RL action masking 的前提） |
| 這條知識適用於哪些 constraint？ | ✗ 只能比字串 | ✓ 指向 primitive |

primitive 不是憑空設計的 —— [`tools/constraint-algebra/`](../../../../tools/constraint-algebra/) 把 engine 全部 50 條 built-in 逐一改寫，量出需要哪些。

## 兩種 selector，混用會被擋下來

這是最容易寫錯的地方，所以在型別上就分開：

- **index set**（`tiers` `cols` `rows` `layers`）是**迭代域**，給 `per` 走。
- **var set**（`edges` `vias` `named`）解析成 **CP-SAT BoolVar**，給 `count` 數。

`count(cols(...))` 沒有意義，驗證時就報錯，不會等到求解才炸。

## `along` vs `touch`：一個真實的坑

```
edges(col=0, match="along")   兩個端點都在 col 0   -> 18 條
edges(col=0, match="touch")   任一端點在 col 0     -> 26 條
```

engine 的邊界禁止規則要的是 **touch**。用錯會靜默少選 8 條，constraint 看起來正常但其實是錯的。`tests/test_algebra.py::TestSelectorFidelity` 就是為了釘住這件事。

## 怎麼用

```python
from src.cellgen.algebra.plugin import register_dir
register_dir("src/cellgen/algebra/specs")   # 放在 plugin 檔裡
```

註冊後它就是一般的 constraint plugin —— 同一個 registry、同一份 manifest、同樣可開關、同樣會被記錄。代數不另外開一套 hook，必須一條一條對著現有 engine 證明自己。

## 已驗證到什麼程度

`prohibit_left_boundary` 對 `routing.prohibit_routing_to_left_cell_boundaries` 做了三層驗證（`tests/test_algebra.py`）：

| 驗證 | 結果 |
|---|---|
| 停用 built-in、換成代數 → objective | **1021.0 = 1021.0** ✅ |
| 對照組：停用但不替代 → objective | **1020.0 ≠ 1021.0** ✅ 證明測試非空 |
| 真實 instance 上比對選到的邊集合 | **26 = 26，逐一相同** ✅ |

比 objective 相等更強的是第三層 —— objective 可能碰巧相同，集合不會。

> ⚠️ 目前只驗證了 **1 條**。覆蓋率實驗說有 20 條可組合，其餘 19 條尚未逐一證明。

## 還沒做的 primitive

`terms.UNIMPLEMENTED` 列了 6 個。用到會報出名字，不會給一個看似可用其實不對的東西：

| primitive | 擋住 | 為什麼需要 |
|---|---:|---|
| `iff` | 7 | 雙條件 reification（已實作） |
| `segment_end` | 4 | 線段端點（EOL、pin extension） |
| `run_length` | 3 | 連續長度下限（MAR） |
| `lex_leq` | 2 | 字典序，對稱破除 |
| `sliding_window` | 1 | 連續 N 欄 |
| `entry_point` | 1 | net 進入 pin 的節點 |

## 不在範圍內

覆蓋率實驗量到 **28% 的 built-in 不該進代數**：

- **模型骨架**（流量守恆、arc/edge 連結、樹結構）—— 定義「繞線是什麼」，沒人會想組合它。
- **非 constraint** —— 建變數、剪定義域、收目標界。

代數只要覆蓋規則層。這才是 primitive 數量壓得住的原因。
<!-- auto:end -->
