/** 給 Agent 用: how another agent or tool connects (A2A, MCP, AG-UI, REST), all copy-paste. */
import { API_ROOT, BASE, dataOf, useSoft } from './gapi'
import { CodeBlock, CopyBtn, H2, NotReady, Panel, Term, Waiting } from './kit'

const CARD_URL = `${API_ROOT}/.well-known/agent-card.json`
const PY = 'D:/STDcellgenerator/.venv/Scripts/python.exe'

// Kept in step with docs/agent-protocols.md.
const MCP_CLAUDE = `claude mcp add cellgen-platform -e CELLGEN_API_URL=${API_ROOT} \\
  -- ${PY} -m cellgen_platform.mcp_server`
const MCP_JSON = JSON.stringify({
  mcpServers: {
    'cellgen-platform': {
      command: PY,
      args: ['-m', 'cellgen_platform.mcp_server'],
      env: { CELLGEN_API_URL: API_ROOT, PYTHONUTF8: '1' },
    },
  },
}, null, 2)
const MCP_OPENCODE = JSON.stringify({
  mcp: {
    'cellgen-platform': {
      type: 'local',
      command: [PY, '-m', 'cellgen_platform.mcp_server'],
      environment: { CELLGEN_API_URL: API_ROOT, CELLGEN_MCP_OPERATOR: 'local_model' },
      enabled: true,
    },
  },
}, null, 2)
const MCP_ONE_CALL = 'layout_cell("NAND2_X1", "FinFET_4T_SH", "solve")'
const AGUI_CURL = `curl -N ${BASE}/agui -H "Content-Type: application/json" -d '{
  "threadId": "t1", "runId": "r1",
  "state": {"cell": "INV_X1", "preset": "FinFET_4T_SH", "time_limit": 30},
  "messages": [{"id": "m1", "role": "user", "content": "排這顆 cell"}],
  "tools": [], "context": [], "forwardedProps": {"mode": "solve"}}'`
const AGUI_TS = `import { HttpAgent } from "@ag-ui/client";

const agent = new HttpAgent({ url: "${BASE}/agui" });
agent.setState({ cell: "NAND2_X1", preset: "FinFET_4T_SH", time_limit: 30 });
agent.addMessage({ id: "m1", role: "user", content: "排這顆 cell" });

await agent.runAgent(
  { forwardedProps: { mode: "agent" } },
  {
    onToolCallStartEvent: ({ event }) => console.log("tool", event.toolCallName),
    onToolCallResultEvent: ({ event }) => console.log("result", JSON.parse(event.content)),
    onRunFinishedEvent: ({ event }) => console.log("done", event.result),
    onRunErrorEvent: ({ event }) => console.error(event.message),
  },
);`
const A2A_CURL = `curl -s ${BASE}/a2a -H "Content-Type: application/json" -d '{
  "jsonrpc": "2.0", "id": 1, "method": "message/send",
  "params": {"message": {"role": "user", "messageId": "m-1", "kind": "message",
    "parts": [{"kind": "data", "data": {"skill": "layout-cell", "cell": "NAND2_X1",
                                        "preset": "FinFET_4T_SH", "mode": "solve"}}]}}}'`
const A2A_TEXT = '{"kind": "text", "text": "route NAND2_X1 on FinFET_4T_SH"}'
const REST = `# 開一筆工作紀錄、求解、結束
curl -s -X POST ${BASE}/episodes -H "Content-Type: application/json" \\
  -d '{"task": "layout INV_X1", "operator": "human", "config": {"cell": "INV_X1", "preset": "FinFET_4T_SH"}}'
curl -s -X POST ${BASE}/episodes/ep_xxx/actions -H "Content-Type: application/json" \\
  -d '{"action": "solve_full", "params": {}, "operator": "human"}'
curl -s -X POST ${BASE}/episodes/ep_xxx/actions -H "Content-Type: application/json" \\
  -d '{"action": "finish", "params": {"outcome": "success"}, "operator": "human"}'

# 結果檔案
curl -s ${BASE}/episodes/ep_xxx/files`

export function Agents() {
  const card = useSoft<Record<string, any>>(['agent-card'], CARD_URL)
  const c = dataOf(card.data)

  return (
    <div className="mx-auto w-full max-w-[1100px] px-6 pb-16 pt-8 lg:px-10">
      <h1 className="t-h1 font-bold">給 Agent 用</h1>
      <p className="mt-2 t-lead">別的 AI 或工具，也能用這個系統排版。下面每一段都可以直接複製。</p>
      <p className="mt-2 t-body text-soft">不管是人還是 AI，每一步都走同一個入口，所以都會變成訓練資料。</p>

      <div className="mt-8 g-stack">
        <Panel>
          <H2 icon="plug"><Term k="a2a">A2A</Term>：讓別的 agent 把工作丟過來</H2>
          <p className="mt-2 t-body">別的 agent 先讀這張「名片」，就知道這個系統會做什麼。</p>
          <div className="mt-3 flex flex-wrap items-center gap-3">
            <code className="rounded-lg bg-paper break-all px-3 py-2 t-code">{CARD_URL}</code>
            <CopyBtn text={CARD_URL} label="複製網址" />
          </div>
          <div className="mt-4">
            {card.isLoading ? <Waiting>讀取名片中…</Waiting>
              : c ? (
                <div className="g-stack !gap-3">
                  <p className="t-lead font-bold">{c.name}</p>
                  {c.description && <p className="t-body">{c.description}</p>}
                  {Array.isArray(c.skills) && c.skills.length > 0 && (
                    <ul className="g-stack !gap-2">
                      {c.skills.map((s: any) => (
                        <li key={s.id ?? s.name} className="rounded-xl border-2 border-line-soft bg-paper p-3 t-body">
                          <b>{s.name ?? s.id}</b>{s.description ? `：${s.description}` : ''}
                        </li>
                      ))}
                    </ul>
                  )}
                  <CodeBlock code={JSON.stringify(c, null, 2)} label="複製整張名片" />
                </div>
              ) : <NotReady what="A2A 名片" state={card.data?.state} onRetry={() => card.refetch()} />}
          </div>
          <h3 className="mt-5 t-lead font-bold">送一個排版任務過去</h3>
          <div className="mt-2"><CodeBlock code={A2A_CURL} /></div>
          <p className="mt-3 t-body">也可以只寫一句話，把上面的 parts 換成：</p>
          <div className="mt-2"><CodeBlock code={A2A_TEXT} /></div>
          <p className="mt-3 t-body">做完會拿到三樣東西：摘要（三個檢查和分數）、版面圖、檔案清單。</p>
          <p className="mt-2 t-body text-soft">從 A2A 來的呼叫，預設當作雲端 AI：看不到客戶設計。</p>
        </Panel>

        <Panel>
          <H2 icon="code"><Term k="mcp">MCP</Term>：給 Claude、opencode 這類工具</H2>
          <p className="mt-2 t-body">Claude Code 用一行指令加進去：</p>
          <div className="mt-2"><CodeBlock code={MCP_CLAUDE} /></div>
          <p className="mt-4 t-body">或寫在專案的 .mcp.json：</p>
          <div className="mt-2"><CodeBlock code={MCP_JSON} /></div>
          <p className="mt-4 t-body">opencode（opencode.json，本機模型）：</p>
          <div className="mt-2"><CodeBlock code={MCP_OPENCODE} /></div>
          <p className="mt-4 t-body">接好以後，最快的用法是一次呼叫：</p>
          <div className="mt-2"><CodeBlock code={MCP_ONE_CALL} /></div>
          <p className="mt-2 t-body text-soft">會回傳三個檢查、分數和檔案網址。把 "solve" 換成 "agent"，就是讓 AI 一步一步做。</p>
        </Panel>

        <Panel>
          <H2 icon="eye"><Term k="agui">AG-UI</Term>：在網頁上即時看 AI 做事</H2>
          <p className="mt-2 t-body">第 3 站的「現在在做什麼」就是用這個。也可以接 CopilotKit 之類的前端。</p>
          <div className="mt-2"><CodeBlock code={AGUI_CURL} /></div>
          <p className="mt-2 t-body text-soft">mode 用 "solve" 是一鍵求解；用 "agent" 是 AI 一步一步做。</p>
          <p className="mt-4 t-body">用 TypeScript（@ag-ui/client）：</p>
          <div className="mt-2"><CodeBlock code={AGUI_TS} /></div>
        </Panel>

        <Panel>
          <H2 icon="link">REST：直接呼叫</H2>
          <div className="mt-2"><CodeBlock code={REST} /></div>
          <p className="mt-2 t-body">更多說明在專案裡的 docs/agent-protocols.md。完整的 API 清單：
            <a className="ml-2 inline-block py-2 font-bold text-info underline" href={`${API_ROOT}/docs`} target="_blank" rel="noreferrer">{API_ROOT}/docs</a>
          </p>
        </Panel>
      </div>
    </div>
  )
}
