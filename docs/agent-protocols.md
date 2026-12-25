# 給 agent 用的入口：MCP、A2A、AG-UI、REST

平台有四個門，全部走同一條寫入路徑（`ActionService`）：每一步都記成 episode 的事件，驗證器決定成不成功。

| 協定 | 位置 | 適合誰 |
|---|---|---|
| MCP | `python -m cellgen_platform.mcp_server`（stdio） | Claude Code、opencode 這類會呼叫工具的 agent |
| A2A | `GET /.well-known/agent-card.json`、`POST /api/platform/a2a` | 別的 agent 把「幫我排這顆 cell」當任務丟過來 |
| AG-UI | `POST /api/platform/agui`（SSE） | 前端即時看 agent 每一步；CopilotKit 之類的前端 |
| REST | `/api/platform/*` | 所有操作 |

下面的例子都假設 API 開在 `http://localhost:8000`。

## 機密資料

- 機密的 netlist 與 episode **不會**交給雲端操作者（`cloud_model`）。服務層在每個入口都會檢查：開 episode、執行動作、讀狀態、查詢、讀對話。被擋時回 403。
- **MCP**：預設操作者是 `cloud_model`（最安全）。這個 MCP server 也不會把機密 episode 的狀態、檔案、知識證據讀出去。只有在 MCP 用戶端是本機模型（例如 opencode 接 Ollama）時，才設 `CELLGEN_MCP_OPERATOR=local_model`。其他值一律當成 `cloud_model`。
- **A2A**：呼叫者一律當作 `cloud_model`，機密的任務會被拒絕（任務狀態 `rejected`）。只有設了 `CELLGEN_A2A_TRUSTED=1` 才當作 `local_model`。雲端呼叫者自己送來的 netlist 不算機密；但如果系統裡已經有一份同樣內容的機密 netlist，會被拒絕，也不會被改成非機密。
- **雲端模型**：agent 用的模型名稱以 `claude`、`gpt`、`gemini` 開頭（`CELLGEN_CLOUD_MODEL_PREFIXES` 可改），或設了 `CELLGEN_AGENT_CLOUD=1`，整個流程都用 `cloud_model` 身分。

## 1. MCP

工具：`list_actions`、`list_cells`、`open_episode`、`act`、`episode_state`、`search_knowledge`、`flywheel_status`、`result_files(episode_id)`、`layout_cell(cell, preset, mode)`。

最快的用法是一次呼叫：`layout_cell("NAND2_X1", "FinFET_4T_SH", "solve")`，回傳三項檢查、目標值與檔案網址。`mode="agent"` 會讓平台的本地 agent 慢慢做。

Claude Code：

```bash
claude mcp add cellgen-platform -e CELLGEN_API_URL=http://localhost:8000 \
  -- D:/STDcellgenerator/.venv/Scripts/python.exe -m cellgen_platform.mcp_server
```

或寫在 `.mcp.json`：

```json
{
  "mcpServers": {
    "cellgen-platform": {
      "command": "D:/STDcellgenerator/.venv/Scripts/python.exe",
      "args": ["-m", "cellgen_platform.mcp_server"],
      "env": {"CELLGEN_API_URL": "http://localhost:8000", "PYTHONUTF8": "1"}
    }
  }
}
```

opencode（`opencode.json`，本機模型可以用 `local_model`）：

```json
{
  "mcp": {
    "cellgen-platform": {
      "type": "local",
      "command": ["D:/STDcellgenerator/.venv/Scripts/python.exe", "-m", "cellgen_platform.mcp_server"],
      "environment": {"CELLGEN_API_URL": "http://localhost:8000", "CELLGEN_MCP_OPERATOR": "local_model"},
      "enabled": true
    }
  }
}
```

## 2. A2A（v0.3，JSON-RPC）

先拿 agent card：

```bash
curl http://localhost:8000/.well-known/agent-card.json
```

技能：`layout-cell`（netlist 或 cell + 製程 → 版面、檢查、檔案）、`ask-knowledge`、`flywheel-status`。

送一個排版任務（DataPart）。`message/send` 預設會等任務做完才回；`"configuration": {"blocking": false}` 會馬上回，之後用 `tasks/get` 查。

```bash
curl -s http://localhost:8000/api/platform/a2a -H "Content-Type: application/json" -d '{
  "jsonrpc": "2.0", "id": 1, "method": "message/send",
  "params": {"message": {"role": "user", "messageId": "m-1", "kind": "message",
    "parts": [{"kind": "data", "data": {"skill": "layout-cell", "cell": "NAND2_X1",
                                        "preset": "FinFET_4T_SH", "mode": "solve"}}]}}}'
```

也可以直接寫一句話：`{"kind": "text", "text": "route NAND2_X1 on FinFET_4T_SH"}`。

DataPart 欄位：`skill`、`cell`、`preset`、`netlist_text`（CDL 內容）、`netlist_id`、`episode_id`（接續一個 episode）、`mode`（`solve` 預設，或 `agent`）、`time_limit`、`model`、`max_steps`；`ask-knowledge` 用 `query`。

任務狀態：`submitted → working → completed | failed | canceled`；機密被擋是 `rejected`。完成的任務有三個 artifact：

- `summary`：`{episode_id, cell, preset, status, verified, objective, checks: {solver, structure, lvs}, metrics, steps}`
- `layout-image`：版面圖（FilePart，PNG 網址；有圖才有）
- `files`：`{episode_id, files: [{kind, name, url, mime}], layout_image_url}`

其他方法：`tasks/get {id, historyLength?}`、`tasks/cancel {id}`、`message/stream`（SSE，每行一個 JSON-RPC 回應：先是 Task，再來是 `status-update` 與 `artifact-update`，最後一個 `final: true`）。

錯誤碼：`-32700` JSON 壞了、`-32600` 不是 JSON-RPC、`-32601` 沒有這個方法、`-32602` 參數錯、`-32001` 找不到任務、`-32002` 任務已結束不能取消、`-32003` 不支援推播。

Python：

```python
import time, httpx

A2A = "http://localhost:8000/api/platform/a2a"

def rpc(method, params, rid=1):
    r = httpx.post(A2A, json={"jsonrpc": "2.0", "id": rid, "method": method, "params": params}, timeout=900)
    r.raise_for_status()
    return r.json()["result"]

task = rpc("message/send", {
    "message": {"role": "user", "messageId": "m-1", "kind": "message",
                "parts": [{"kind": "data", "data": {"skill": "layout-cell", "cell": "INV_X1",
                                                    "preset": "FinFET_4T_SH", "mode": "solve"}}]},
    "configuration": {"blocking": False}})
while task["status"]["state"] not in ("completed", "failed", "canceled", "rejected"):
    time.sleep(1)
    task = rpc("tasks/get", {"id": task["id"]})
summary = next(a for a in task["artifacts"] if a["name"] == "summary")["parts"][0]["data"]
print(summary["verified"], summary["objective"], summary["checks"])
```

串流：

```bash
curl -N http://localhost:8000/api/platform/a2a -H "Content-Type: application/json" -d '{
  "jsonrpc": "2.0", "id": 2, "method": "message/stream",
  "params": {"message": {"role": "user", "messageId": "m-2", "kind": "message",
    "parts": [{"kind": "text", "text": "route INV_X1 on FinFET_4T_SH"}]}}}'
```

## 3. AG-UI（SSE 事件流）

`POST /api/platform/agui`，內容是 RunAgentInput：

```json
{"threadId": "t1", "runId": "r1",
 "state": {"cell": "NAND2_X1", "preset": "FinFET_4T_SH", "time_limit": 30},
 "messages": [{"id": "m1", "role": "user", "content": "排這顆 cell"}],
 "tools": [], "context": [], "forwardedProps": {"mode": "agent"}}
```

- `state`：`{episode_id}` 接續一個 episode；或 `{cell, preset, netlist_id?, netlist_text?, time_limit?}` 開新的（操作者 `local_model`）。
- 最後一則 user 訊息是任務說明。
- `forwardedProps.mode`：`agent`（預設，本地 agent）、`solve`（一鍵求解，不用 LLM）、`scripted`（照 `forwardedProps.script` 跑，測試用）。其他：`model`、`max_steps`、`finish`（solve 模式要不要結束 episode；新 episode 預設會結束）。
- 每個事件是一行 `data: <json>`，後面一個空行。用戶端斷線，agent 會在下一步停下，episode 以 abandoned 結束。
- `GET /api/platform/agui/info`：agent 說明、模式、state 的 JSON Schema、事件名稱。

事件（依出現順序）：

| 事件 | 內容 |
|---|---|
| `RUN_STARTED` | `threadId, runId` |
| `STATE_SNAPSHOT` | `snapshot: {episode_id, cell, preset, netlist_id, status, operator, confidential, best_objective, last_status, verified, checks: {solver, structure, lvs}, metrics, steps, layout_image_url, layout_url}`；開始與結束各一次 |
| `STEP_STARTED` / `STEP_FINISHED` | `stepName: "turn N"`，每一輪一對 |
| `TEXT_MESSAGE_START` / `CONTENT` / `END` | `messageId, role: "assistant"`／`delta`：agent 說的話 |
| `TOOL_CALL_START` / `ARGS` / `END` | `toolCallId, toolCallName`／`delta`（參數 JSON 字串） |
| `TOOL_CALL_RESULT` | `messageId, toolCallId, role: "tool", content`（精簡結果的 JSON 字串：`status, objective, delta, verifier_pass, error`；被擋下的 finish 是 `refused, nudge`） |
| `STATE_DELTA` | `delta`：JSON Patch（RFC 6902），每次求解與結束後 |
| `CUSTOM` `briefing` | `value: {shown_entry_ids, predictor_version, turn, ranking}`：這一輪給 agent 看了哪些知識條目 |
| `CUSTOM` `nudge` | `value: {text}`：agent 太早放棄，被推回去 |
| `RUN_FINISHED` | `result: {episode_id, outcome, best_objective, verified, checks, files: [{kind, name, url, mime, bytes?, path?}]}` |
| `RUN_ERROR` | `message, code`（例如 `http_403` 機密被擋、`http_409` episode 已結束） |

範例（solve 模式，省略 timestamp）：

```text
data: {"type": "RUN_STARTED", "threadId": "t1", "runId": "r1"}
data: {"type": "STATE_SNAPSHOT", "snapshot": {"episode_id": "ep_1a2b3c4d5e", "cell": "INV_X1", "preset": "FinFET_4T_SH", "status": "open", "best_objective": null, "checks": {"solver": null, "structure": null, "lvs": null}, "layout_image_url": null, ...}}
data: {"type": "STEP_STARTED", "stepName": "turn 1"}
data: {"type": "TOOL_CALL_START", "toolCallId": "call_solve_full", "toolCallName": "solve_full"}
data: {"type": "TOOL_CALL_ARGS", "toolCallId": "call_solve_full", "delta": "{}"}
data: {"type": "TOOL_CALL_END", "toolCallId": "call_solve_full"}
data: {"type": "TOOL_CALL_RESULT", "messageId": "tool_call_solve_full", "toolCallId": "call_solve_full", "role": "tool", "content": "{\"action\": \"solve_full\", \"status\": \"OPTIMAL\", \"objective\": 1030.0, \"verifier_pass\": true, ...}"}
data: {"type": "STATE_DELTA", "delta": [{"op": "replace", "path": "/best_objective", "value": 1030.0}, {"op": "replace", "path": "/checks/solver", "value": true}, ...]}
data: {"type": "STEP_FINISHED", "stepName": "turn 1"}
data: {"type": "STEP_STARTED", "stepName": "turn 2"}
data: {"type": "TOOL_CALL_START", "toolCallId": "call_finish", "toolCallName": "finish"}
...
data: {"type": "STATE_SNAPSHOT", "snapshot": {..., "status": "success", "best_objective": 1030.0, "verified": true}}
data: {"type": "RUN_FINISHED", "threadId": "t1", "runId": "r1", "result": {"episode_id": "ep_1a2b3c4d5e", "outcome": "success", "best_objective": 1030.0, "files": [{"kind": "res", "url": "/api/platform/results/12/files/res", ...}, {"kind": "layout", "url": "/api/platform/events/12/layout"}]}}
```

curl：

```bash
curl -N http://localhost:8000/api/platform/agui -H "Content-Type: application/json" -d '{
  "threadId": "t1", "runId": "r1", "state": {"cell": "INV_X1", "preset": "FinFET_4T_SH"},
  "messages": [{"id": "m1", "role": "user", "content": "排這顆 cell"}],
  "tools": [], "context": [], "forwardedProps": {"mode": "solve"}}'
```

TypeScript（`@ag-ui/client`）：

```ts
import { HttpAgent } from "@ag-ui/client";

const agent = new HttpAgent({ url: "http://localhost:8000/api/platform/agui" });
agent.setState({ cell: "NAND2_X1", preset: "FinFET_4T_SH", time_limit: 30 });
agent.addMessage({ id: "m1", role: "user", content: "排這顆 cell" });

await agent.runAgent(
  { forwardedProps: { mode: "agent" } },
  {
    onStateSnapshotEvent: ({ event }) => console.log("state", event.snapshot),
    onStateDeltaEvent: ({ event }) => console.log("patch", event.delta),
    onTextMessageContentEvent: ({ event }) => console.log("agent:", event.delta),
    onToolCallStartEvent: ({ event }) => console.log("tool", event.toolCallName),
    onToolCallResultEvent: ({ event }) => console.log("result", JSON.parse(event.content)),
    onCustomEvent: ({ event }) => console.log(event.name, event.value),
    onRunFinishedEvent: ({ event }) => console.log("done", event.result),
    onRunErrorEvent: ({ event }) => console.error(event.message),
  },
);
```

不用套件時，`fetch` 讀 `response.body`，用 `\n\n` 切開，去掉 `data: ` 後 `JSON.parse` 即可。

## 4. REST

```bash
# 開 episode、求解、結束
curl -s -X POST http://localhost:8000/api/platform/episodes -H "Content-Type: application/json" \
  -d '{"task": "layout INV_X1", "operator": "human", "config": {"cell": "INV_X1", "preset": "FinFET_4T_SH"}}'
curl -s -X POST http://localhost:8000/api/platform/episodes/ep_xxx/actions -H "Content-Type: application/json" \
  -d '{"action": "solve_full", "params": {}, "operator": "human"}'
curl -s -X POST http://localhost:8000/api/platform/episodes/ep_xxx/actions -H "Content-Type: application/json" \
  -d '{"action": "finish", "params": {"outcome": "success"}, "operator": "human"}'

# 結果檔案
curl -s http://localhost:8000/api/platform/episodes/ep_xxx/files
curl -s -O http://localhost:8000/api/platform/results/12/files/res
```

所有動作與參數：`GET /api/platform/meta`。

## 5. Agent 的保護機制

- **太早放棄**：qwen3:8b 常常還沒試就呼叫 `finish`。還沒有通過驗證的版面、而且還有步數時，平台會把 `finish` 擋回去，告訴它下一步可以試什麼（例如「還沒有通過驗證的版面，還有步數；可試 enable_dummy_slots count 2，再 solve_full。」）。每次執行最多擋 `CELLGEN_AGENT_NUDGES` 次（預設 2；設 0 關掉）。被擋下的 finish 會記成一筆 note 事件。
- **ReplayLLM(db, episode_id)**：把錄下來的 episode 的 assistant 回覆與工具呼叫照順序重播，不用模型、不用 GPU，可做離線測試與展示。
- **ScriptedLLM([...])**：照清單回覆，測試用。

## 6. 設定

| 環境變數 | 預設 | 說明 |
|---|---|---|
| `CELLGEN_MCP_OPERATOR` | `cloud_model` | MCP server 的操作者；只接受 `cloud_model`、`local_model` |
| `CELLGEN_API_URL` | `http://localhost:8000` | MCP server 連的 API |
| `CELLGEN_A2A_TRUSTED` | `0` | `1`：A2A 呼叫者當作 `local_model`，可用機密資料 |
| `CELLGEN_A2A_URL` | `http://localhost:8000/api/platform/a2a` | agent card 上寫的網址 |
| `CELLGEN_A2A_BLOCK_TIMEOUT` | `600` | `message/send` 最多等幾秒 |
| `CELLGEN_AGENT_NUDGES` | `2` | 太早放棄時最多推回幾次 |
| `CELLGEN_CLOUD_MODEL_PREFIXES` | `claude,gpt,gemini` | 哪些模型名稱算雲端模型 |
| `CELLGEN_AGENT_CLOUD` | `0` | `1`：agent 的模型一律當雲端模型 |
