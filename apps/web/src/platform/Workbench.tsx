import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { ActionForm } from './ActionForm'
import { api, type EventRow, type Layout } from './api'
import { LayoutView } from './LayoutView'
import { Timeline } from './Timeline'
import {
  Btn, Empty, EpisodeStatus, ErrorLine, Field, OperatorBadge, Panel, Stat, SubTabs, ago, fmt, inputCls,
} from './ui'

export function Workbench({ episodeId, onOpen }: { episodeId: string | null; onOpen: (id: string | null) => void }) {
  return (
    <div className="grid h-full min-h-0 auto-rows-[40rem] gap-3 overflow-auto p-3 scroll-thin xl:auto-rows-auto xl:grid-cols-[17rem_minmax(0,1fr)_21rem] xl:overflow-hidden">
      <NewEpisode onOpen={onOpen} current={episodeId} />
      {episodeId ? <EpisodeView id={episodeId} /> : (
        <Panel className="xl:col-span-2">
          <Empty>
            <div className="max-w-md space-y-2">
              <p className="text-sm text-ink-200">選一顆 cell，開一個 episode。</p>
              <p>你可以自己一步步操作，也可以交給地端 agent（{'qwen3:8b'}）。不論誰操作，每一步都會被記錄，成為訓練資料。</p>
            </div>
          </Empty>
        </Panel>
      )}
    </div>
  )
}

// ------------------------------------------------------------------ setup
function NewEpisode({ onOpen, current }: { onOpen: (id: string | null) => void; current: string | null }) {
  const qc = useQueryClient()
  const meta = useQuery({ queryKey: ['meta'], queryFn: api.meta })
  const [preset, setPreset] = useState('FinFET_4T_SH')
  const [netlist, setNetlist] = useState<string>('')
  const [cell, setCell] = useState('NAND2_X1')
  const [task, setTask] = useState('把線長和 via 數壓低，最後要通過驗證。')
  const [limit, setLimit] = useState(60)
  const cells = useQuery({ queryKey: ['cells', preset, netlist], queryFn: () => api.cells(preset, netlist || null) })
  const netlists = useQuery({ queryKey: ['netlists'], queryFn: api.netlists })
  const open = useQuery({ queryKey: ['episodes', 'open'], queryFn: () => api.episodes('?status=open&limit=20'), refetchInterval: 5000 })
  const ping = useQuery({ queryKey: ['ping'], queryFn: api.ping, refetchInterval: 30000 })

  useEffect(() => {
    const list = cells.data?.cells ?? []
    if (list.length && !list.find((c) => c.cell === cell)) setCell(list[0].cell)
  }, [cells.data, cell])

  const config = { preset, cell, netlist_id: netlist || null, time_limit: limit }
  const create = useMutation({
    mutationFn: () => api.createEpisode({ task, config }),
    onSuccess: (ep) => { qc.invalidateQueries({ queryKey: ['episodes'] }); onOpen(ep.id) },
  })
  const agent = useMutation({
    mutationFn: (policy: string) => api.startAgent({ task, config, policy }),
    onSuccess: (run) => { qc.invalidateQueries({ queryKey: ['episodes'] }); onOpen(run.episode_id) },
  })

  return (
    <div className="flex min-h-0 flex-col gap-3">
      <Panel title="新的 episode" bodyClass="space-y-2.5 p-3">
        <Field label="製程 preset">
          <select className={inputCls} value={preset} onChange={(e) => setPreset(e.target.value)}>
            {(meta.data?.presets ?? [preset]).map((p) => <option key={p}>{p}</option>)}
          </select>
        </Field>
        <Field label="Netlist" hint="上傳的 SPICE／CDL 在「實驗區 → Netlist → Layout」">
          <select className={inputCls} value={netlist} onChange={(e) => setNetlist(e.target.value)}>
            <option value="">preset 內建元件庫</option>
            {netlists.data?.netlists.map((n) => <option key={n.id} value={n.id}>{n.name}（{n.cells.length} cells）</option>)}
          </select>
        </Field>
        <Field label="Cell">
          <select className={inputCls} value={cell} onChange={(e) => setCell(e.target.value)}>
            {cells.data?.cells.map((c) => (
              <option key={c.cell} value={c.cell}>{c.cell}{c.transistors ? `  ·  ${c.transistors}T ${c.nets}N` : ''}</option>
            ))}
          </select>
        </Field>
        <Field label="任務（給 agent 的話，也是事後標註的起點）">
          <textarea className={`${inputCls} h-16`} value={task} onChange={(e) => setTask(e.target.value)} />
        </Field>
        <Field label="每次求解時間上限（秒）">
          <input type="number" className={inputCls} value={limit} min={5} max={3600}
            onChange={(e) => setLimit(Number(e.target.value))} />
        </Field>
        <div className="flex flex-wrap gap-1.5 pt-1">
          <Btn tone="primary" onClick={() => create.mutate()} disabled={create.isPending}>我自己操作</Btn>
          <Btn onClick={() => agent.mutate('llm')} disabled={agent.isPending || ping.data?.reachable === false}
            title={ping.data?.reachable === false ? 'Ollama 連不上' : ''}>交給地端 agent</Btn>
          <Btn tone="quiet" onClick={() => agent.mutate('scripted')} disabled={agent.isPending}
            title="不用 LLM 的基準策略：依預測器排序嘗試">腳本策略</Btn>
        </div>
        <ErrorLine error={create.error ?? agent.error} />
        <div className="flex items-center gap-1.5 border-t border-ink-800 pt-2 text-[11px] text-ink-400">
          <span className={`h-1.5 w-1.5 rounded-full ${ping.data?.reachable ? 'bg-diff' : ping.isLoading ? 'bg-ink-500' : 'bg-poly'}`} />
          {ping.data?.reachable
            ? <>Ollama 可連線 · {ping.data.model}{ping.data.model_available ? '' : '（模型未安裝）'}</>
            : ping.isLoading ? '檢查 Ollama…' : `Ollama 連不上（${ping.data?.base_url ?? ''}）`}
        </div>
      </Panel>
      <Panel title="進行中" bodyClass="overflow-auto scroll-thin">
        {open.data?.episodes.length ? (
          <ul className="divide-y divide-ink-800">
            {open.data.episodes.map((e) => (
              <li key={e.id}>
                <button onClick={() => onOpen(e.id)}
                  className={`w-full px-3 py-2 text-left text-xs hover:bg-ink-850 ${current === e.id ? 'bg-ink-850' : ''}`}>
                  <div className="flex items-center gap-2">
                    <span className="font-medium text-ink-100">{e.initial_config.cell}</span>
                    <OperatorBadge op={e.operator} />
                    <span className="ml-auto text-[10.5px] text-ink-500">{ago(e.created_at)}</span>
                  </div>
                  <div className="truncate text-[11px] text-ink-400">{e.task || e.id}</div>
                </button>
              </li>
            ))}
          </ul>
        ) : <Empty>沒有進行中的 episode。</Empty>}
      </Panel>
    </div>
  )
}

// ---------------------------------------------------------------- episode
function EpisodeView({ id }: { id: string }) {
  const qc = useQueryClient()
  const meta = useQuery({ queryKey: ['meta'], queryFn: api.meta })
  const runs = useQuery({ queryKey: ['agent-runs'], queryFn: api.agentRuns, refetchInterval: 2000 })
  const run = runs.data?.runs.find((r) => r.episode_id === id && r.status === 'running')
  const ep = useQuery({
    queryKey: ['episode', id], queryFn: () => api.episode(id),
    refetchInterval: (q) => (run || q.state.data?.progress ? 1500 : q.state.data?.status === 'open' ? 5000 : false),
  })
  const [selected, setSelected] = useState<EventRow | null>(null)
  const [tab, setTab] = useState<'chat' | 'brain' | 'model' | 'image'>('brain')
  useEffect(() => setSelected(null), [id])

  const stepLayout = useQuery({
    queryKey: ['layout', selected?.id], queryFn: () => api.layout(selected!.id), enabled: !!selected,
  })
  const act = useMutation({
    mutationFn: ({ name, params }: { name: string; params: Record<string, unknown> }) => api.act(id, name, params),
    onSettled: () => { qc.invalidateQueries({ queryKey: ['episode', id] }); setSelected(null) },
  })
  const close = useMutation({
    mutationFn: (outcome: string) => api.close(id, outcome, outcome === 'success' ? '人工確認完成' : '人工放棄'),
    onSettled: () => { qc.invalidateQueries({ queryKey: ['episode', id] }); qc.invalidateQueries({ queryKey: ['episodes'] }) },
  })
  const finish = useMutation({
    mutationFn: () => api.act(id, 'finish', { outcome: 'success', summary: '人工確認完成' }),
    onSettled: () => { qc.invalidateQueries({ queryKey: ['episode', id] }); qc.invalidateQueries({ queryKey: ['episodes'] }) },
  })
  const override = useMutation({
    mutationFn: (e: EventRow) => api.override(id, { action: e.action, params: e.params, seq: e.seq }, null,
      window.prompt('為什麼推翻這一步？（這段話會成為偏好資料的說明）') ?? ''),
    onSettled: () => qc.invalidateQueries({ queryKey: ['episode', id] }),
  })
  const stop = useMutation({ mutationFn: () => api.stopAgent(run!.id) })

  const data = ep.data
  const st = data?.state
  const events = data?.events ?? []
  const layout: Layout | null = (selected ? stepLayout.data : st?.layout) ?? null
  const best = st?.best_result
  const last = st?.last_result
  const m = (selected?.result?.metrics ?? last?.metrics ?? {}) as Record<string, number>
  const isOpen = data?.status === 'open'

  return (
    <>
      <div className="flex min-h-0 flex-col gap-3">
        <Panel bodyClass="p-3 space-y-3">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h1 className="text-xl font-semibold text-ink-100">{data?.initial_config.cell ?? '…'}</h1>
            {data && <EpisodeStatus status={data.status} />}
            {data && <OperatorBadge op={data.operator} />}
            <span className="font-mono text-[11px] text-ink-500">{id}</span>
            {data?.confidential && <span className="text-[11px] text-m0">機密設計</span>}
            <span className="ml-auto text-xs text-ink-400">
              {data?.progress ? <span className="text-m1">{data.progress}…</span>
                : run ? <span className="text-m1">agent 執行中 · 第 {run.steps} 輪</span> : null}
            </span>
          </div>
          {data?.task && <p className="text-[13px] text-ink-300">{data.task}</p>}
          <div className="grid grid-cols-3 gap-4 border-t sm:grid-cols-5 border-ink-800 pt-3">
            <Stat label="最佳 objective" value={fmt(best?.objective)} sub={best ? `第 ${best.seq} 步` : '尚未求解'} />
            <Stat label={selected ? `第 ${selected.seq} 步 objective` : '最新 objective'}
              value={fmt(selected?.result?.objective ?? last?.objective)} sub={selected?.result?.status ?? last?.status} />
            <Stat label="via 數" value={fmt(m.via_count)} sub={`線長 ${fmt(m.wirelength)}`} />
            <Stat label="cell 寬度" value={fmt(m.cell_width)} sub={`翻轉 ${fmt(m.flipped)} 顆`} />
            <Stat label="獨立驗證"
              value={(selected?.result ?? last)?.verifier?.pass ? <span className="text-diff">通過</span>
                : (selected?.result ?? last) ? <span className="text-poly">未通過</span> : '—'}
              sub={(selected?.result ?? last)?.verifier?.checks?.drc?.state === 'not_configured' ? 'DRC deck 未設定' : undefined} />
          </div>
        </Panel>
        <Panel title={selected ? `第 ${selected.seq} 步的版面（${selected.action}）` : '目前版面'}
          actions={selected && <Btn tone="quiet" small onClick={() => setSelected(null)}>回到最新</Btn>}
          bodyClass="p-3">
          <LayoutView layout={layout} />
        </Panel>
        <Panel className="flex-1" bodyClass="flex min-h-0 flex-col">
          <div className="px-3 pt-1">
            <SubTabs value={tab} onChange={setTab} items={[
              ['brain', '大腦建議'], ['chat', `Agent 對話（${data?.messages?.length ?? 0}）`], ['model', '目前模型'], ['image', '引擎出圖'],
            ]} />
          </div>
          <div className="min-h-0 flex-1 overflow-auto p-3 scroll-thin">
            {tab === 'brain' && <BrainTab id={id} stamp={`${events.length}-${events.filter((e) => e.result).length}`} />}
            {tab === 'chat' && <ChatTab messages={data?.messages ?? []} />}
            {tab === 'model' && (
              <pre className="whitespace-pre-wrap font-mono text-[11px] text-ink-300">
                {st ? `${st.summary}\n\n${JSON.stringify(st.config, null, 2)}` : '…'}
              </pre>
            )}
            {tab === 'image' && (
              (selected ?? events.filter((e) => e.result && e.result.status !== 'QUERY').at(-1))
                ? <img alt="engine render" className="max-h-[420px] rounded bg-white"
                    src={`${(import.meta.env.VITE_API_BASE ?? 'http://localhost:8000')}/api/platform/events/${(selected ?? events.filter((e) => e.result && e.result.status !== 'QUERY').at(-1))!.id}/image`} />
                : <Empty>還沒有求解結果。</Empty>
            )}
          </div>
        </Panel>
      </div>

      <div className="flex min-h-0 flex-col gap-3">
        <Panel title="操作（與 agent 用同一組 action）"
          actions={isOpen && (
            <>
              {run && <Btn tone="danger" small onClick={() => stop.mutate()}>停止 agent</Btn>}
              <Btn small onClick={() => finish.mutate()} disabled={!best}>完成</Btn>
              <Btn tone="quiet" small onClick={() => close.mutate('abandoned')}>放棄</Btn>
            </>
          )}
          bodyClass="p-3">
          {isOpen && meta.data ? (
            <>
              <ActionForm actions={meta.data.actions} busy={act.isPending} disabled={!!run}
                onRun={(name, params) => act.mutate({ name, params })} />
              {run && <p className="mt-2 text-[11px] text-ink-500">agent 執行中時暫停手動操作；要接手請先停止 agent。</p>}
              <ErrorLine error={act.error} />
            </>
          ) : <p className="text-xs text-ink-400">這個 episode 已結束（{data?.status}）。{data?.hindsight_goal && <>結果：{data.hindsight_goal}</>}</p>}
        </Panel>
        <Panel title={`步驟（${events.length}）`} className="flex-1" bodyClass="overflow-auto scroll-thin">
          <Timeline events={events} selected={selected?.id} onSelect={setSelected}
            onOverride={isOpen ? (e) => override.mutate(e) : undefined} />
        </Panel>
      </div>
    </>
  )
}

function BrainTab({ id, stamp }: { id: string; stamp: string }) {
  const brief = useQuery({ queryKey: ['brief', id, stamp], queryFn: () => api.brief(id) })
  const rank = useQuery({ queryKey: ['rank', id, stamp], queryFn: () => api.rank(id) })
  const rows = useMemo(() => (rank.data?.ranking ?? []).slice(0, 8), [rank.data])
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)] gap-4">
      <div>
        <h3 className="mb-1.5 text-xs font-semibold text-ink-300">地端 agent 這一輪會讀到的內容</h3>
        <pre className="whitespace-pre-wrap font-mono text-[11px] leading-relaxed text-ink-300">{brief.data ?? '…'}</pre>
      </div>
      <div>
        <h3 className="mb-1.5 text-xs font-semibold text-ink-300">隱式大腦：候選動作排序</h3>
        <table className="w-full text-[11px]">
          <thead className="text-ink-500"><tr><th className="pb-1 text-left font-normal">動作</th><th className="text-right font-normal">預期 Δ</th><th className="text-right font-normal">P(可行)</th></tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i} className="border-t border-ink-800">
                <td className="py-1 pr-2 font-mono text-ink-200">{r.chain ?? r.action}</td>
                <td className="text-right">{r.expected_rel_delta == null ? <span className="text-ink-500">?</span>
                  : <span className={r.expected_rel_delta < 0 ? 'text-diff' : 'text-poly'}>{(r.expected_rel_delta * 100).toFixed(1)}%</span>}</td>
                <td className="text-right text-ink-300">{fmt(r.p_feasible)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-2 text-[10.5px] text-ink-500">資料不足時顯示「?」；來源欄位會說明是模型還是經驗平均。到「訓練與評估」訓練預測器。</p>
      </div>
    </div>
  )
}

function ChatTab({ messages }: { messages: { seq: number; role: string; content: string; tool_calls?: any; name?: string | null }[] }) {
  if (!messages.length) return <Empty>這個 episode 沒有對話（人或腳本操作）。</Empty>
  return (
    <ol className="space-y-2">
      {messages.filter((mm) => mm.role !== 'system').map((mm) => (
        <li key={mm.seq} className="text-xs">
          <span className={`mr-2 text-[10.5px] ${mm.role === 'assistant' ? 'text-m1' : mm.role === 'tool' ? 'text-ink-500' : 'text-m0'}`}>
            {mm.role === 'assistant' ? 'agent' : mm.role === 'tool' ? `tool · ${mm.name}` : mm.role}
          </span>
          {mm.content && <span className={`whitespace-pre-wrap ${mm.role === 'tool' ? 'font-mono text-[10.5px] text-ink-500' : 'text-ink-200'}`}>
            {mm.role === 'tool' ? mm.content.slice(0, 400) : mm.content}</span>}
          {mm.tool_calls?.map((c: any, i: number) => (
            <div key={i} className="mt-0.5 font-mono text-[11px] text-m1">→ {c.function.name}({c.function.arguments})</div>
          ))}
        </li>
      ))}
    </ol>
  )
}
