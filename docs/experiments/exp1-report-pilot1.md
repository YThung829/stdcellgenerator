# 實驗 1 結果：驗證器把關的顯式知識

產生時間：2026-12-22 02:59　　設計：`exp1-verifier-gate.md`　　episode 數：87　　任務數：29　　seed 數：1

| 變體 | n | 成功率 | 達標率（BKS 1% 內） | 平均差距（成功者） | 平均求解次數 | 平均秒數 | 引用率 | 引用未驗證條目 |
|---|---|---|---|---|---|---|---|---|
| V0 無知識 | 29 | 34% | 34% | 0.1% | 3.7 | 235 | 0% | 0 |
| V1 把關 | 29 | 45% | 38% | 1.9% | 5.1 | 324 | 0% | 0 |
| V2 不把關 | 29 | 55% | 55% | 0.0% | 4.7 | 502 | 0% | 0 |

## 配對比較（以任務為單位，達標率差，95% bootstrap 信賴區間）

- V1 把關 − V0 無知識：+3.4%（-6.9% ~ +13.8%），29 個任務
- V1 把關 − V2 不把關：-17.2%（-31.0% ~ -3.4%），29 個任務
- V2 不把關 − V0 無知識：+20.7%（+6.9% ~ +37.9%），29 個任務

## 每個任務

| 製程 | Cell | BKS | V0 | V1 | V2 |
|---|---|---|---|---|---|
| CFET_4T_SH | AOI22XOR2_X1 | 19712.0 | ✗ | ✗ | ✓ |
| CFET_4T_SH | LHQ_X1 | 17237.0 | ✓ | ✓ | ✓ |
| CFET_4T_SH | XOR2AOI22_X1 | 19592.0 | ✗ | ○ | ✓ |
| FinFET_2M0_SH | AND4_X1 | - | ✗ | ✗ | ✗ |
| FinFET_2M0_SH | AOI22XOR2_X1 | - | ✗ | ✗ | ✗ |
| FinFET_2M0_SH | LHQ_X1 | - | ✗ | ✗ | ✗ |
| FinFET_2M0_SH | NOR4_X1 | - | ✗ | ✗ | ✗ |
| FinFET_2M0_SH | XOR2AOI22_X1 | - | ✗ | ✗ | ✗ |
| FinFET_2M0_SH | XOR2_X1 | - | ✗ | ✗ | ✗ |
| FinFET_3T_SH | AOI22XOR2_X1 | - | ✗ | ✗ | ✗ |
| FinFET_3T_SH | LHQ_X1 | 19399.0 | ✓ | ✓ | ✓ |
| FinFET_3T_SH | XOR2AOI22_X1 | - | ✗ | ✗ | ✗ |
| FinFET_3T_SH | XOR2_X1 | - | ✗ | ✗ | ✗ |
| FinFET_4T_SH | AOI22XOR2_X1 | 19334.0 | ✓ | ✓ | ✓ |
| FinFET_4T_SH | LHQ_X1 | 17283.0 | ✓ | ✓ | ✓ |
| FinFET_4T_SH | XOR2AOI22_X1 | 19334.0 | ✗ | ✓ | ✓ |
| FinFET_4T_SH_0M2 | AOI22XOR2_X1 | - | ✗ | ✗ | ✗ |
| FinFET_4T_SH_0M2 | LHQ_X1 | - | ✗ | ✗ | ✗ |
| FinFET_4T_SH_0M2 | XOR2AOI22_X1 | - | ✗ | ✗ | ✗ |
| FinFET_4T_SH_0M2 | XOR2_X1 | - | ✗ | ✗ | ✗ |
| FinFET_4T_SH_1M2 | AOI22XOR2_X1 | 19334.0 | ✗ | ✓ | ✓ |
| FinFET_4T_SH_1M2 | LHQ_X1 | 17283.0 | ✓ | ✓ | ✓ |
| FinFET_4T_SH_1M2 | XOR2AOI22_X1 | 19334.0 | ✓ | ✓ | ✓ |
| QFET_4T_SH | AND3_X1 | 5028.0 | ✓ | ✓ | ✓ |
| QFET_4T_SH | AND4_X1 | 5030.0 | ✓ | ✓ | ✓ |
| QFET_4T_SH | AOI22XOR2_X1 | 9108.0 | ✗ | ✗ | ✓ |
| QFET_4T_SH | LHQ_X1 | 8990.0 | ✓ | ○ | ✓ |
| QFET_4T_SH | XOR2AOI22_X1 | 9091.0 | ✗ | ✗ | ✓ |
| QFET_4T_SH | XOR2_X1 | 5035.0 | ✓ | ✓ | ✓ |

✓ 達標　○ 通過驗證但未達標　✗ 未通過

