# 參考實作：CellGenerator 平台

標準元件（standard cell）自動擺放與繞線平台，CP-SAT 求解器（SMTCellUCSD 2.0）。程式在 `services/platform/cellgen_platform/`，以下路徑都相對於該目錄。

目前等級：**L3 完成，L4 部分**（見 §4 已知差距）。

## 1. 元件對照

| 框架元件 | 在這裡是 | 位置 |
|---|---|---|
| Task | 「把某個 cell 在某個製程下擺繞完」 | `service.py` `create_episode` |
| State | `ModelConfig`：製程預設、cell、覆寫參數、積木組合、注入的擺放 | `modelconfig.py` |
| Action API | 22 個有型別、有版本的動作，`@action` 註冊，同一份定義產生 HTTP、tool schema、MCP | `actions.py`、`router.py`、`mcp_server.py` |
| 操作者 | `human`、`cloud_model`、`local_model`、`auto_explore`、`replay` | `service.py` `OPERATORS` |
| Runner | 每次求解起一個子行程跑 CP-SAT | `runner.py` |
| Verifier | solver／routed／structure（從 `.res` 幾何重推）／drc（未設定時回報 `not_configured`） | `verifier.py` |
| Scorer | 參考成本計分：把被調整的邊成本換回參考值 | `score.py` |
| Featurizer | 網表統計＋設定＋結果 → 向量、摘要、標籤 | `features.py` |
| Episode Store | SQLite：episodes、events、results、messages、features、model_gaps | `db.py`、`service.py` |
| 顯式層 | playbook（條件 → 建議，計數、證據、狀態）、積木、案例、wiki | `knowledge.py`、`blocks.py` |
| 反思與整理 | 反思器（最多 2 輪自我修正）、只准新增的整理器、確定性去重與合併 | `reflection.py`、`knowledge.py` `reflect`／`refine` |
| 隱式層 | 動作效果預測器（成功率＋相對改善，成對排序準確率） | `predictor.py` |
| 權重層 | SFT／DPO 匯出、Agent Lightning RL 任務與 reward | `datasets.py`、`rl/agl_agent.py` |
| 評估 | 固定 test 任務集、變體比較、評估歷史 | `explore.py` `evaluate`／`eval_history` |
| 地端 agent | Ollama qwen3:8b，簡報含 playbook 條目編號 | `agent.py` |

## 2. 原則如何落地

| 原則 | 做法 | 位置 |
|---|---|---|
| P1 | UI、MCP、地端 agent、探索器全都呼叫 `ActionService.execute` | `service.py` |
| P2 | 事件只增；`relabel` 與 `set_split` 是獨立操作；重播比 status 與目標值，不比幾何 | `service.py` `replay` |
| P3 | 開局後製程鎖定（`the process is fixed for this episode`）；DRC 未設定不算通過 | `actions.py`、`verifier.py` |
| P4 | 參考成本計分；CFET 改 via 成本時算不準，回報缺值 | `score.py` |
| P5 | 顯式（分鐘）、預測器（手動觸發訓練）、SFT/DPO/RL 匯出 | 如上 |
| P6 | 簡報中每條建議附 `[pb-NNNN]`／`[in-NNNN]`，簡報存進 messages | `knowledge.py` `context_for_agent`、`reflection.py` `shown_bullet_ids` |
| P7 | 「有幫助」需驗證通過；洞見以候選進入並標「UNPROVEN」；合併由程式做，全部寫 `playbook_log` | `reflection.py` `admissible`、`knowledge.py` |
| P8 | 知識 ingest 與離線反思跳過 test split | `knowledge.py` |
| P9 | `cloud_model` 不得開啟機密 episode；匯出預設排除機密 | `service.py` `create_episode`、`datasets.py` |
| P10 | `override`、`take_over` 是事件；runner 成功但結構驗證失敗記進 `model_gaps` | `service.py`、`verifier.py` |

## 3. 踩過的坑（已修）

| 坑 | 症狀 | 修法 |
|---|---|---|
| 規則側門 | agent 可以繞開規則後「通過」 | 關閉側門、開局後鎖定製程（commit 3f8639f） |
| 以求解器目標值當分數 | 調低 via 成本就「變好」 | 參考成本計分 |
| 要求重播幾何一致 | 同設定連跑四次得到三種版面 | 重播改比指標 |
| 釘選狀態黏住 | agent 不懂為什麼結果不變 | 修正釘選殘留（commit 1ea5f3c） |
| 反思直接寫 wiki | 小模型寫出針對單一 cell 的錯誤建議 | 改為 ACE 流程，洞見從候選開始 |

## 4. 已知差距（往 L4 還缺）

| 差距 | 違反 | 說明 |
|---|---|---|
| 預測器樣本沒有排除 test split | 不變式 2、P8 | `predictor.py` `build_samples` 只排除 replay，test episode 也會被拿來訓練 |
| 評估結果沒有回寫 | P5（L4） | 評估不會決定預測器或權重的上線與回退，也不影響 playbook 升級 |
| 預測器版本直接上線 | P5（L4） | agent 永遠讀最新版本，沒有和前一版比較 |
| 機密限制只在開局檢查 | P9 | 匯出有排除，但沒有針對「機密 episode 的內容不進任何雲端呼叫」的整體不變式測試 |
| 核心與領域未分開 | 框架化 | 22 個動作中多數是 cell 專用；Episode Store、知識層、評估尚未抽成與領域無關的套件 |
