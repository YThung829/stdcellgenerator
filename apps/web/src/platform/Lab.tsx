import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api } from './api'
import { openRow } from './keys'
import { LayoutView } from './LayoutView'
import { Btn, Empty, ErrorLine, Field, Panel, fmt, inputCls } from './ui'

/** Experiment zone, part two: re-route one placement many ways. */
export function RoutingSweep({ onOpen }: { onOpen: (id: string) => void }) {
  const [cell, setCell] = useState('AOI21_X1')
  const [preset, setPreset] = useState('FinFET_4T_SH')
  const [variants, setVariants] = useState(
    '[\n' + [{ via_cost: 3 }, { via_cost: 6 }, { via_cost: 1 }, { metal_cost: 2 }, { limit_m2_usage: false }]
      .map((v) => '  ' + JSON.stringify(v)).join(',\n') + '\n]')
  const [chosenJob, setJobId] = useState<string | null>(null)
  const [picked, setPicked] = useState<number | null>(null)
  // After a reload, reattach to the most recent sweep still held by the API.
  const jobs = useQuery({ queryKey: ['jobs'], queryFn: api.jobs, enabled: !chosenJob })
  const jobId = chosenJob ?? jobs.data?.jobs.find((j) => j.kind === 'sweep')?.id ?? null
  const meta = useQuery({ queryKey: ['meta'], queryFn: api.meta })
  const cells = useQuery({ queryKey: ['cells', preset, ''], queryFn: () => api.cells(preset) })
  const job = useQuery({ queryKey: ['job', jobId], queryFn: () => api.job(jobId!), enabled: !!jobId,
    refetchInterval: (q) => (!q.state.error && q.state.data?.status === 'running' ? 1500 : false) })
  const summaryRows = (job.data?.summary as { rows?: { event_id: number }[] } | undefined)?.rows
  // Until a row is clicked, show the first variant's layout.
  const shown = picked ?? summaryRows?.[0]?.event_id ?? null
  const layout = useQuery({ queryKey: ['layout', shown], queryFn: () => api.layout(shown!), enabled: !!shown })
  const start = useMutation({
    mutationFn: () => api.sweep({ cell, preset, variants: JSON.parse(variants) }),
    onSuccess: (j) => { setJobId(j.id); setPicked(null) },
  })
  const summary = job.data?.summary as { episode?: string; anchor_objective?: number; rows?: any[] } | undefined
  return (
    <div className="grid h-full min-h-0 auto-rows-[minmax(34rem,auto)] gap-3 overflow-auto p-3 scroll-thin lg:auto-rows-auto lg:grid-cols-[19rem_minmax(0,1fr)] lg:overflow-hidden">
      <Panel title="繞線參數掃描" bodyClass="p-3 space-y-2.5">
        <p className="text-[13px] text-ink-400">先解一次 placement 當基準，把它固定住，再用每組參數只重新繞線。每次都是一個 action，會進資料庫，成為預測器的樣本。</p>
        <Field label="preset"><select className={inputCls} value={preset} onChange={(e) => setPreset(e.target.value)}>
          {(meta.data?.presets ?? [preset]).map((p) => <option key={p}>{p}</option>)}</select></Field>
        <Field label="cell"><select className={inputCls} value={cell} onChange={(e) => setCell(e.target.value)}>
          {cells.data?.cells.map((c) => <option key={c.cell} value={c.cell}>{c.cell}{c.transistors ? ` · ${c.transistors}T` : ''}</option>)}</select></Field>
        <Field label="參數組合（JSON 陣列；成本權重或 solver option）" hint={`可用：metal_cost, via_cost, virtual_edge_cost, ${Object.keys(meta.data?.solver_options ?? {}).slice(3, 8).join(', ')}…`}>
          <textarea className={`${inputCls} h-36 font-mono`} value={variants} onChange={(e) => setVariants(e.target.value)} />
        </Field>
        <Btn tone="primary" onClick={() => start.mutate()} disabled={start.isPending || job.data?.status === 'running'}>開始掃描</Btn>
        <ErrorLine error={start.error} />
      </Panel>
      <div className="flex min-h-0 flex-col gap-3">
        <Panel title={summary?.episode ? `結果（基準 objective ${fmt(summary.anchor_objective)}）` : '結果'}
          actions={summary?.episode && <Btn small tone="quiet" onClick={() => onOpen(summary.episode!)}>在工作台開啟</Btn>}
          bodyClass="overflow-auto scroll-thin">
          {summary?.rows?.length ? (
            <table className="w-full text-[13px]">
              <thead className="text-left text-xs text-ink-500"><tr>{['參數', '狀態', 'objective', 'via', '線長', '時間', '驗證'].map((h) => <th key={h} className="px-3 py-2 font-normal">{h}</th>)}</tr></thead>
              <tbody>
                {summary.rows.map((r) => {
                  const best = Math.min(...summary.rows!.filter((x) => x.objective != null).map((x) => x.objective))
                  return (
                    <tr key={r.event_id} {...openRow(() => setPicked(r.event_id))}
                      className={`cursor-pointer border-t border-ink-800 hover:bg-ink-850 ${shown === r.event_id ? 'bg-ink-850' : ''}`}>
                      <td className="px-3 py-1.5 font-mono text-ink-200">{JSON.stringify(r.variant)}</td>
                      <td className="px-3 text-ink-300">{r.status}</td>
                      <td className={`px-3 ${r.objective === best ? 'font-semibold text-diff' : 'text-ink-100'}`}>{fmt(r.objective)}</td>
                      <td className="px-3 text-ink-300">{fmt(r.via_count)}</td>
                      <td className="px-3 text-ink-300">{fmt(r.wirelength)}</td>
                      <td className="px-3 text-ink-400">{fmt(r.walltime, 1)} s</td>
                      <td className={`px-3 ${r.verifier ? 'text-diff' : 'text-poly'}`}>{r.verifier ? '通過' : '未通過'}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          ) : <Empty>{job.data?.status === 'running' ? `執行中… ${job.data.done}/${job.data.total}` : '設定參數後開始掃描。'}</Empty>}
        </Panel>
        <Panel title="選中那一組的版面" className="flex-1" bodyClass="p-3">
          <LayoutView layout={layout.data ?? null} height={300} />
        </Panel>
      </div>
    </div>
  )
}

const SAMPLE = `* 2-input AND built from NAND + INV
.SUBCKT MY_AND2 A B VDD VSS Z
MM0 n1 A net0 VSS nmos_rvt w=46.0n l=16n nfin=2
MM1 net0 B VSS VSS nmos_rvt w=46.0n l=16n nfin=2
MM2 n1 A VDD VDD pmos_rvt w=46.0n l=16n nfin=2
MM3 n1 B VDD VDD pmos_rvt w=46.0n l=16n nfin=2
MM4 Z n1 VSS VSS nmos_rvt w=46.0n l=16n nfin=2
MM5 Z n1 VDD VDD pmos_rvt w=46.0n l=16n nfin=2
.ENDS
`

/** Experiment zone, part three: SPICE / CDL netlist in, layout out. */
export function NetlistToLayout({ onOpen }: { onOpen: (id: string) => void }) {
  const qc = useQueryClient()
  const [text, setText] = useState(SAMPLE)
  const [name, setName] = useState('my_cells')
  const [confidential, setConfidential] = useState(true)
  const [preset, setPreset] = useState('FinFET_4T_SH')
  const meta = useQuery({ queryKey: ['meta'], queryFn: api.meta })
  const netlists = useQuery({ queryKey: ['netlists'], queryFn: api.netlists })
  const upload = useMutation({
    mutationFn: () => api.uploadNetlist(text, name, confidential),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['netlists'] }),
  })
  const run = useMutation({
    mutationFn: async ({ nid, cell }: { nid: string; cell: string }) => {
      const ep = await api.createEpisode({ task: `Generate the layout of ${cell} from an uploaded netlist`,
        config: { preset, cell, netlist_id: nid, time_limit: 120 }, confidential })
      onOpen(ep.id)
      await api.act(ep.id, 'solve_full', {})
      return ep
    },
  })
  return (
    <div className="grid h-full min-h-0 grid-rows-2 gap-3 p-3 lg:grid-rows-1 lg:grid-cols-[minmax(0,1fr)_24rem]">
      <Panel title="Netlist → Layout" bodyClass="flex min-h-0 flex-col gap-2.5 p-3">
        <p className="text-[13px] text-ink-400">貼上 SPICE／CDL 的 .SUBCKT（電晶體層級）。存檔後用選定 preset 的製程與格子生成版面。標為機密的 netlist 不會給雲端模型、不會進匯出資料集。</p>
        <textarea className={`${inputCls} min-h-0 flex-1 font-mono text-[12px]`} value={text} onChange={(e) => setText(e.target.value)} />
        <div className="flex items-end gap-2">
          <Field label="名稱"><input className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <label className="flex items-center gap-1.5 pb-1 text-[13px] text-ink-300">
            <input type="checkbox" checked={confidential} onChange={(e) => setConfidential(e.target.checked)} />機密（客戶設計）
          </label>
          <Btn tone="primary" onClick={() => upload.mutate()} disabled={upload.isPending}>儲存 netlist</Btn>
        </div>
        <ErrorLine error={upload.error} />
      </Panel>
      <Panel title="已上傳" bodyClass="overflow-auto scroll-thin p-3 space-y-3"
        actions={<select className={`${inputCls} w-36`} value={preset} onChange={(e) => setPreset(e.target.value)}>
          {(meta.data?.presets ?? [preset]).map((p) => <option key={p}>{p}</option>)}</select>}>
        {netlists.data?.netlists.length ? netlists.data.netlists.map((n) => (
          <div key={n.id} className="rounded border border-ink-800 p-2.5 text-[13px]">
            <div className="flex items-center gap-2"><span className="font-medium text-ink-100">{n.name}</span>
              <span className="font-mono text-xs text-ink-500">{n.id}</span>
              {n.confidential && <span className="text-xs text-m0">機密</span>}</div>
            <div className="mt-1.5 flex flex-wrap gap-1">
              {n.cells.map((c) => <Btn key={c} small onClick={() => run.mutate({ nid: n.id, cell: c })} disabled={run.isPending}>生成 {c}</Btn>)}
            </div>
          </div>
        )) : <Empty>還沒有上傳的 netlist。</Empty>}
        {run.isPending && <p className="text-[13px] text-accent">求解中，工作台已開啟這個 episode…</p>}
        <ErrorLine error={run.error} />
      </Panel>
    </div>
  )
}
