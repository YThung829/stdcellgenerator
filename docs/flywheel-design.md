# 資料飛輪設計：把 KNS 的機制接進 STDcellgenerator

日期：2026-12-25　　分支：`claude/agent-native-platform`
依據：KNS（`D:\kns-core`，論文與函式庫）的結論＋本 repo 現況。開發區與實驗區保留，平台把兩區接進同一個飛輪。

## 0. 從 KNS 帶過來的東西

| KNS 機制 | 在 KNS 的位置 | 在本平台的落點 |
|---|---|---|
| 單一動作路徑、append-only 可重播 episode（P1、P2） | `kns/service.py`、`kns/store.py` | 已有：`ActionService.execute`、events/results |
| 領域外掛 run → verify → score（P3、P4） | `kns/domain.py` | 已有：runner → verifier（solver、structure、邏輯 LVS）→ score |
| 一致性 gate：只在驗證過的 episode 上計數 | `KnowledgeStore.count` | 已有：`classify` ＋ `R.admissible` |
| **精確度 gate**（P7）：條目指名的動作要經驗證器重播，support ≥ 5 且 Wilson 下界 ≥ 0.8 才收 | `kns/knowledge.py` `passes_precision`、`Rules` | **新增**：F3 |
| 簡報附條目編號、記錄誰被看到／被引用（P6） | `KnowledgeStore.briefing` | **補完**：F4 歸因表 |
| UNPROVEN 標記（只會讓模型多看一眼，不會讓它拒絕） | 論文 dose 實驗 | 已有；UNPROVEN 最多 2 條，VERIFIED 要過精確度 gate |
| 只有指名具體動作的教訓有用 | 論文主結論 | 反思產生的心得要指名動作才進 playbook；純文字心得只留 wiki |
| 依精確度排序（依 support 排序比隨機還差） | `gate_analysis.py` | 簡報排序改用精確度下界 |
| 資料分級路由：機密不上雲、不匯出 | `llm_hf.py`、`export.py` | 補完：F12 |
| 權重層：已驗證範例做 QLoRA；要含「被拒後修正」範例；標籤精確度決定成敗 | `experiments/ft_data.py`、`ft_train.py`、`kns/llm_hf.py` | **新增**：F7，沿用 `D:\kns-core\.venv-train` |
| 一致性檢查 `python -m kns check`（不變式 1、2、5、6） | `kns/conformance.py` | **新增**：F13 |
| 配對 bootstrap、McNemar | `kns/evaluate.py` | **新增**：F8 晉升 gate |

## 1. 三個區、一個飛輪

```
 開發區（sandbox＋opencode）        實驗區（experiments＋worker）         平台（Action API）
  寫積木 → smoke → artifact ───────► artifact × cells 批次跑 ──F9──► episode（script）
        ▲                                 │                                │
        │F10 backlog                      │F8 評估／F3 精確度探針            │F1 所有操作者都走這條
        │                                 ▼                                ▼
  知識缺口（relax_rule、          ◄── 晉升決定 ◄── held-out 評估 ◄──  驗證：solver／structure／LVS
  compose 失敗、卡住的 cell）                                              │
                                                                          ▼ episode 關閉
                     ┌──────────────── 顯式層 F2–F4 ────────────────┐  ┌── 隱式層 F5–F6 ──┐  ┌── 權重層 F7 ──┐
                     │ ingest → 動作條目計數 → 精確度 gate → 簡報    │  │ 樣本 → 重訓 → gate │  │ SFT → QLoRA →  │
                     │ 反思 → 心得（指名動作才進 playbook）          │  │ → 排名進簡報       │  │ 評估 → 啟用    │
                     └───────────────────────────────────────────────┘  └───────────────────┘  └───────────────┘
                                          │ 下一個 episode 的簡報、排名、模型
                                          ▼
                                      操作者（人、本地 agent、雲端 agent 經 MCP、explore、library_run）
```

## 2. 資料流

| 代號 | 流 | 觸發 | 輸入 → 輸出 | 現況 |
|---|---|---|---|---|
| F1 | 操作 | 任何操作者 | 動作 → 求解 → 驗證 → 計分 → events/results | 有 |
| F2 | 顯式 ingest | episode 關閉（train、非 replay） | 動作條目計數、cases、wiki；反思 → 心得候選 | 有；反思預設關 |
| F3 | 精確度 gate | 條目 support 夠時；定期探針 | 紀錄精確度＋實驗區重播探針 → Wilson 下界 → VERIFIED／退役 | **新增** |
| F4 | 簡報與歸因 | agent 每一輪 | VERIFIED／AVOID／UNPROVEN／案例／排名（附編號）→ 記錄看到與引用 | 部分；歸因要結構化 |
| F5 | 隱式訓練 | 新樣本數 ≥ N | 樣本 → 候選版本 → 與現行版本比 → 晉升或拒絕 | 有訓練；**缺 gate 與自動觸發** |
| F6 | 隱式使用 | agent 每一輪 | 排名＋版本號進簡報；記錄預測 vs 實際 | 部分 |
| F7 | 權重層 | 手動或排程 | SFT 匯出（工具呼叫格式＋修正範例）→ QLoRA → 本地服務 → 評估 → 啟用 | **新增** |
| F8 | 評估與晉升 | 候選出現時 | held-out test 任務 → 成功率、達標率 → 配對比較 → 晉升紀錄 | 部分（eval 有、不寫回） |
| F9 | 實驗區橋接 | 實驗 run 完成 | run 結果 → 平台 episode（script、附 artifact）→ F2、F5、BKS | **新增** |
| F10 | 開發區 backlog | 知識缺口出現 | relax_rule 指出的規則、compose 失敗、卡住的 cell → 開發區待辦 | **新增** |
| F11 | 資料生成 | 手動或排程 | library_run、explore → 卡住的 cell 交給老師 → episode | 有（實驗腳本） |
| F12 | 資料分級 | 每個出口 | 機密：不上雲、不匯出、不進雲端簡報；本地可用 | 部分（只在開 episode 時查） |
| F13 | 一致性檢查 | 每次 tick、CI | 不變式 1、2、5、6、7 → 報告 | **新增** |

### 串接原則

1. **只有一條寫入路徑**：所有來源（UI、agent、MCP、explore、library_run、實驗區橋接、評估）都經 `ActionService`，或用 `record_external`（橋接專用），不另開寫資料庫的路。
2. **事件驅動、各層不互相呼叫**：episode 關閉 → `on_finish` 掛鉤依序觸發 F2（同步）、F3 重算受影響條目（同步、便宜）、F5 樣本計數（達門檻才在背景重訓）。昂貴的工作（反思、探針、評估、權重訓練）由飛輪排程器排隊，不擋 API。
3. **每個晉升都有 gate 且留紀錄**：條目（精確度）、預測器版本（不劣於現行）、權重版本（評估不劣於 base）都寫進 `promotions` 表，UI 看得到為什麼升／不升。
4. **test split 只當裁判**：不進知識、不進預測器樣本、不進 SFT（F13 不變式 2 檢查）。
5. **機密在每個出口檢查**，不是只在入口。

## 3. 資料表（各模組自己負責建表／加欄位，在自己的 `__init__` 裡 `CREATE TABLE IF NOT EXISTS`／`ALTER TABLE ... ADD COLUMN`）

| 表／欄位 | 擁有者 | 內容 |
|---|---|---|
| `playbook` 加 `fired, correct, precision_lb, data_class, probed_at` | explicit | 精確度與資料分級 |
| `brief_log(episode_id, seq, entry_id, kind, cited)` | explicit | 歸因 |
| `precision_probes(id, entry_id, episode_id, state_seq, outcome, score_before, score_after, run_at)` | explicit | 探針紀錄 |
| `predictor_versions` 加 `status, eval, promoted_at` | implicit | candidate／active／rejected |
| `prediction_log(episode_id, seq, version, action_key, predicted, realized)` | implicit | 校準 |
| `weights_versions(version, name, base, adapter_path, data_manifest, status, eval, created_at)` | weights | 權重登錄 |
| `promotions(id, ts, kind, subject, decision, reason, metrics)` | flywheel | 所有晉升決定 |
| `flywheel_runs(id, stage, started_at, finished_at, status, detail)` | flywheel | 排程紀錄 |
| `bridge_runs(run_id, episode_id, imported_at)` | bridge | 實驗 run 對應的 episode |

## 4. API（掛在 `/api/platform`，新端點放在 `cellgen_platform/routes/<模組>.py`）

| 方法 | 路徑 | 擁有者 | 回傳 |
|---|---|---|---|
| GET | `/knowledge/playbook`（既有，加欄位） | explicit | 每條加 `fired, correct, precision_lb, verified, data_class` |
| POST | `/knowledge/precision/probe` `{entry_id?: str, max_states?: int}` | explicit | `{job_id}` |
| GET | `/knowledge/precision/{entry_id}` | explicit | 精確度、探針紀錄 |
| GET | `/knowledge/attribution?entry_id=&episode_id=` | explicit | 看到／引用／結果 |
| GET | `/predictor`（既有，加欄位） | implicit | 版本含 `status, eval` |
| POST | `/predictor/train`（既有）→ 候選＋gate 決定 | implicit | `{version, status, reason, metrics}` |
| POST | `/predictor/promote/{version}` | implicit | 手動晉升 |
| GET | `/predictor/calibration` | implicit | 預測 vs 實際 |
| GET | `/weights` | weights | 版本列表、啟用中的模型 |
| POST | `/weights/export` `{include_recovery: bool}` | weights | SFT 檔案與統計 |
| POST | `/weights/train` `{base, name, dataset}` | weights | `{job_id}` |
| POST | `/weights/{version}/serve`、`/weights/{version}/activate` | weights | 狀態 |
| POST | `/bridge/import-run/{run_id}` | bridge | `{episode_id}` |
| GET | `/devzone/backlog` | bridge | `[{kind, title, detail, episodes, count}]` |
| GET | `/flywheel/status` | flywheel | 每個流的計數、最後執行、待辦、gate 決定 |
| POST | `/flywheel/tick` | flywheel | 立即跑到期的階段 |
| GET | `/check` | flywheel | 不變式報告 |
| GET | `/promotions` | flywheel | 晉升紀錄 |
| GET | `/health/ready` | flywheel | 各元件就緒狀態 |

## 5. 不變式（F13）

1. 事件溯源：由 events 重建的狀態 = episode 的最終狀態。
2. test split 不出現在知識證據、cases、預測器樣本、SFT 匯出。
3. （保留）
4. （保留）
5. 條目計數 = 記錄中的 COUNT 事件數；同一 episode 不重複計同一條。
6. VERIFIED（active）條目至少引用一個驗證通過的 episode，且精確度下界 ≥ 門檻。
7. 機密 episode 不出現在匯出檔、雲端操作者的訊息與簡報。

## 6. 工作分配（同一個 checkout，各自擁有檔案）

| 包 | 擁有的檔案 | 可小幅新增的共用檔 |
|---|---|---|
| explicit 顯式層 | `knowledge.py`、`reflection.py`、新 `precision.py`、`routes/knowledge_gate.py`、`tests/test_knowledge_gate.py` | `router.py` 既有 `/knowledge/playbook`、`platform.py` [explicit]、`config.py`、`migrate.py`（recount 尾端一行） |
| implicit 隱式層 | `predictor.py`、`features.py`、`routes/predictor_gate.py`、`tests/test_predictor_gate.py` | `router.py` 既有三個 predictor 端點、`platform.py` [implicit]、`config.py` |
| weights 權重層 | 新 `weights/`、`datasets.py`、`routes/weights.py`、`tests/test_weights.py` | `platform.py` [weights] 與 `Platform.chat_client`、`config.py` |
| bridge 兩區橋接 | `services/api/**`（`main.py` 的平台掛載除外）、`services/worker/**`、新 `bridge.py`、`routes/bridge.py`、`tests/test_bridge.py` | `service.py`（新增 `record_external` 一個方法）、`platform.py` [bridge] |
| flywheel 飛輪＋維運 | 新 `flywheel.py`、`check.py`、`suite.py`、`explore.py`、`routes/flywheel.py`、`scripts/**`、`docs/platform-runbook.md`、`tests/test_flywheel.py` | `platform.py` [flywheel]、`config.py` |
| operator 協定 | `agent.py`、`mcp_server.py`、新 `protocols/`（AG-UI、A2A）、`routes/agui.py`、`routes/a2a.py`、`docs/agent-protocols.md`、`tests/test_operator.py` | `service.py`（操作者與資料分級檢查）、`config.py` |
| ui 前端 | `apps/web/**` | 無 |
| docs 文件與簡報 | `README.md`、`docs/presentation/**`、`docs/images/*`（新檔）、`examples/**` | 無 |

規則：不 commit、不用 `git stash/checkout/reset/clean`；共用檔只用小範圍 Edit，改之前重讀；不改 `engine/`；不動 `data/experiments/`、`data/platform/`（測試用 tmp 目錄）；少用 Ollama 與真實引擎。

## 7. 整合契約（各包對外提供的函式；飛輪與前端只呼叫這些）

| 提供者 | 介面 | 說明 |
|---|---|---|
| explicit | `Knowledge.context_for_agent(st, episode_id=, turn=, operator=)` | 簡報；有 episode_id 就記歸因；`cloud_model` 不給機密 |
| explicit | `cellgen_platform.precision.probe_due(platform, limit=10) -> dict` | 同步跑到期的精確度探針，回傳摘要 |
| explicit | `Knowledge.recompute_precision()`、`Knowledge.reflect_pending(llm, limit) -> dict` | 重算精確度；補做反思（飛輪在 LLM 可用時呼叫） |
| implicit | `EffectPredictor.maybe_retrain(min_new) -> dict or None` | 新樣本夠就訓練候選版並過 gate |
| implicit | `EffectPredictor.log_shown(episode_id, turn, ranking)`、`calibration() -> dict` | 記錄給 agent 看的排名、校準 |
| weights | `cellgen_platform.weights.registry(platform)` → `.list()`、`.active_model()`、`.activate(v)` | 權重版本與啟用中的模型 |
| weights | `python -m cellgen_platform.weights export / train / serve / eval ...` | CLI；夜間佇列用 |
| bridge | `cellgen_platform.bridge.import_run(platform, run) -> episode_id`、`devzone_backlog(platform) -> list` | 實驗 run 進平台；開發區待辦 |
| bridge | `ActionService.record_external(...)` | 外部結果走同一條驗證與計分 |
| flywheel | `platform.flywheel.status()`、`.tick()`、`cellgen_platform.check.run(db) -> dict` | 飛輪狀態、立即執行、不變式 |
| 全部 | `cellgen_platform.promotions.record(db, kind, subject, decision, reason, metrics)` | 所有晉升決定都記在 `promotions` 表 |

## 8. 給人用的流程（前端的「站」）

使用者可能有閱讀障礙：每站只做一件事，字少、字大、有圖示；每站都固定回答三件事——**要做什麼、要看什麼、東西在哪**——並有一個大大的「下一站」按鈕。

| 站 | 名稱 | 做什麼 | 看什麼 | 拿到什麼 |
|---|---|---|---|---|
| 1 | 放電路 | 上傳 netlist（.cdl/.sp）或點範例 | 讀到幾顆電晶體、幾個 cell | 電路已存進系統 |
| 2 | 選製程 | 點一張製程卡（FinFET、CFET、QFET…） | 每種製程一句話說明 | — |
| 3 | 開始排版 | 選「AI 幫我做」「我自己來」或「一鍵求解」 | AI 每一步在做什麼（AG-UI 即時串流） | — |
| 4 | 看結果 | 看版面圖與檢查 | 三個勾：求解、結構、邏輯 LVS；面積與線長；和最佳紀錄比 | — |
| 5 | 拿檔案 | 下載 | — | GDS、LEF、版面 JSON、報告，以及在硬碟上的位置 |
| 6 | 教系統 | 按「好／不好」或寫一句話 | 系統這次學到什麼、哪些規則通過精確度門檻 | — |

進階站（原本的分頁都保留）：知識庫、訓練（預測器與微調）、實驗區、開發區、Agent 工作台、系統狀態（飛輪與健康檢查）。

## 9. 給 agent 用的入口

| 協定 | 位置 | 用途 |
|---|---|---|
| MCP | `python -m cellgen_platform.mcp_server`（stdio） | opencode、Claude 等工具型 agent 直接呼叫動作 |
| A2A | `GET /.well-known/agent-card.json`、`POST /api/platform/a2a`（JSON-RPC：`message/send`、`message/stream`、`tasks/get`、`tasks/cancel`） | 其他 agent 把「幫我排這顆 cell」當任務丟過來 |
| AG-UI | `POST /api/platform/agui`（SSE 事件流） | 前端即時顯示 agent 每一步；也可接 CopilotKit 之類的前端 |
| REST | `/api/platform/*` | 一切操作都走 Action API |

A2A 呼叫者預設當作雲端操作者（不給機密），除非 `CELLGEN_A2A_TRUSTED=1`。

## 10. 19:00 後的夜間佇列

開發期間不跑長實驗。`scripts/night-queue.ps1`（或 `python -m cellgen_platform.flywheel night`）依序跑：
1. 實驗 1 用最終程式碼重跑（先備份舊的 runs），跑完出報告；
2. 權重層完整微調＋與 base 模型比較，過 gate 才啟用；
3. 所有到期條目的精確度探針；
4. 預測器重訓＋gate；
5. library_run 補卡住的 cell；
6. 一致性檢查，寫一份摘要。

## 11. 怎麼判斷一步是好是壞（2026-12-26 修正）

| 情況 | 判斷 | 以前錯在哪 |
|---|---|---|
| 只排位置、還沒接線（`solve_placement_only`） | 不判斷（`delta.unrouted`） | 當成失敗。系統因此叫 AI「不要用兩階段解法」 |
| 第一個通過檢查的版圖 | 有幫助（`delta.verified_gained`） | 拿去和沒接線的擺放比分數，被記成「變差」 |
| 有接線的版圖 | 和最近一個**通過檢查**的版圖比 | 和上一步比，不管上一步有沒有接線 |
| 擺放接不了線 | 沒有變化 | 當成「失去可行性」，但本來就還沒有版圖 |
| 模型說「放棄」，但手上有通過檢查的版圖 | 成功，保留那個版圖 | 記成失敗。這種對話仍然不拿去訓練 |
| 人自己按「放棄」 | 照人說的 | 沒有錯 |

其他規則：

- **重播規則時**，要從擺放開始的動作（`route_with_placement` 等）會先放回當時的擺放。沒有擺放的狀態不挑。
- **預測器上線考試**：新舊兩版考同一份沒看過的題目。舊版如果看過題目，就用它當時的資料、拿掉考題，重練一次再考。排名比丟銅板還差的新版不能上線。
- **模型回答的長度上限**是 `CELLGEN_LLM_MAX_TOKENS`（預設 8192）。被截斷的檢討會關掉思考再問一次。
- **寫心得用基礎模型**。微調版只學過操作工具，沒學過寫心得。

舊紀錄要更新時，先備份 `data/platform/episodes.sqlite`，再跑：

```
python -m cellgen_platform.migrate repair-outcomes
python -m cellgen_platform.migrate recount
```
