/**
 * Development zone -> 積木代數: constraints as data.
 *
 * Left: the coverage map (every built-in, its tier on paper, what is proven).
 * Middle: a spec editor with millisecond static validation, save, and the
 * equivalence proof (default vs rule off vs rule replaced by the spec).
 * Right: the block library and the 補積木 queue (missing primitives, with how
 * many built-ins each one blocks and how often agents asked for it).
 */
import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { get, post, type Job } from './api'
import { Btn, Empty, ErrorLine, Field, Panel, ago, fmt, inputCls } from './ui'

interface Proof { verdict: string; spec_id?: string; created_at: number }
interface AlgebraBlock {
  id: string; origin: string; file: string; stage: string; tech: string[]; description: string
  canonical: string; errors: string[]; valid: boolean; replaces: string | null; author: string | null
  spec: Record<string, unknown>; proof: (Proof & { builtin_id: string; cells: ProofCell[] }) | null
}
interface ProofCell {
  cell: string; candidate_matches: boolean; control_differs: boolean
  baseline: { status: string; objective: number | null }; control: { status: string; objective: number | null }
  candidate: { status: string; objective: number | null; error?: string }
}
interface CoverageRow {
  coverage_id: string; builtin_id: string | null; tier: string; expr?: string; needs: string[]; note?: string
  algebra_blocks: string[]; proof: Proof | null
}
interface Coverage { rows: CoverageRow[]; tiers: Record<string, number>; in_scope: number; composable: number; proven: number; tier_notes: Record<string, string> }
interface Analysis { ok: boolean; errors: string[]; canonical: string | null; duplicate_of: string | null; missing_primitives: string[] }
interface Primitive { primitive: string; implemented: boolean; blocks_builtins: string[]; requests: number; last_request: number | null }

const TIERS: [string, string][] = [
  ['expressible', '可組合'], ['needs_primitive', '需補積木'], ['skeleton', '模型骨架'], ['infra', '非 constraint'],
]
const VERDICT: Record<string, [string, string]> = {
  equivalent: ['已證明等價', 'text-diff border-diff/50'],
  different: ['結果不同', 'text-poly border-poly/50'],
  vacuous: ['測不出差異', 'text-m0 border-m0/50'],
  stopped: ['已停止', 'text-ink-400 border-ink-600'],
}

function VerdictBadge({ v }: { v?: string | null }) {
  if (!v) return null
  const [label, cls] = VERDICT[v] ?? [v, 'text-ink-300 border-ink-600']
  return <span className={`rounded border px-1.5 text-[10.5px] ${cls}`}>{label}</span>
}

const TEMPLATE = {
  schema: 'smtcell/constraint-algebra@1',
  id: 'my_rule',
  stage: 'pre_routing',
  tech: ['FinFET', 'CFET', 'QFET'],
  description: '',
  statements: [{ assert: { count: { of: { edges: { col: 0, match: 'touch' } }, op: '==', k: 0 } } }],
}

export function AlgebraLab() {
  const qc = useQueryClient()
  const blocks = useQuery({ queryKey: ['algebra', 'blocks'], queryFn: () => get<{ blocks: AlgebraBlock[] }>('/algebra/blocks') })
  const coverage = useQuery({ queryKey: ['algebra', 'coverage'], queryFn: () => get<Coverage>('/algebra/coverage') })
  const prims = useQuery({ queryKey: ['algebra', 'prims'], queryFn: () => get<{ primitives: Primitive[] }>('/algebra/primitives') })

  const [text, setText] = useState(JSON.stringify(TEMPLATE, null, 2))
  const [target, setTarget] = useState<string>('')
  const [cells, setCells] = useState('INV_X1, NAND2_X1, NOR2_X1, AOI21_X1')
  const [jobId, setJobId] = useState<string | null>(null)

  // Parse locally first (instant), then the server's static check (milliseconds).
  const parsed = useMemo(() => { try { return { spec: JSON.parse(text) as Record<string, unknown>, err: '' } } catch (e) { return { spec: null, err: String(e) } } }, [text])
  const [analysis, setAnalysis] = useState<Analysis | null>(null)
  useEffect(() => {
    if (!parsed.spec) { setAnalysis(null); return }
    const t = setTimeout(() => {
      post<Analysis>('/algebra/validate', { spec: parsed.spec }).then(setAnalysis).catch((e) => setAnalysis({ ok: false, errors: [String(e)], canonical: null, duplicate_of: null, missing_primitives: [] }))
    }, 300)
    return () => clearTimeout(t)
  }, [parsed.spec])

  const refresh = () => { qc.invalidateQueries({ queryKey: ['algebra'] }) }
  const save = useMutation({
    mutationFn: () => post<Analysis & { id: string; saved: boolean; note?: string }>('/algebra/blocks', { spec: parsed.spec, replaces: target || null }),
    onSuccess: refresh,
  })
  const specId = typeof parsed.spec?.id === 'string' ? parsed.spec.id : ''
  const inLibrary = blocks.data?.blocks.find((b) => b.id === specId)
  const prove = useMutation({
    mutationFn: () => post<Job>('/algebra/prove', {
      spec_id: specId, builtin_id: target, cells: cells.split(/[\s,]+/).filter(Boolean),
    }),
    onSuccess: (j) => setJobId(j.id),
  })
  const job = useQuery({
    queryKey: ['job', jobId], queryFn: () => get<Job>(`/jobs/${jobId}`), enabled: !!jobId,
    refetchInterval: (q) => (!q.state.error && q.state.data?.status === 'running' ? 1500 : false),
  })
  useEffect(() => { if (job.data && job.data.status !== 'running') refresh() }, [job.data?.status]) // eslint-disable-line react-hooks/exhaustive-deps

  const load = (b: AlgebraBlock) => {
    const { ['x-platform']: _meta, ...spec } = b.spec as Record<string, unknown>
    void _meta
    setText(JSON.stringify(spec, null, 2))
    if (b.replaces) setTarget(b.replaces)
  }
  const pickBuiltin = (r: CoverageRow) => {
    if (r.builtin_id) setTarget(r.builtin_id)
  }

  const proofRows = (job.data?.summary as { cells?: ProofCell[]; verdict?: string } | undefined)
  const shownProof = proofRows?.cells ? proofRows : inLibrary?.proof ?? null

  return (
    <div className="grid h-full min-h-0 auto-rows-[40rem] gap-3 overflow-auto p-3 scroll-thin xl:auto-rows-auto xl:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)_minmax(0,0.9fr)] xl:overflow-hidden">
      {/* ------------------------------------------------ coverage map */}
      <Panel title="覆蓋率地圖" bodyClass="overflow-auto scroll-thin"
        actions={coverage.data && <span className="text-[11px] text-ink-400">
          代數範圍 {coverage.data.in_scope} 條 · 紙上可組合 {coverage.data.composable} · <span className="text-diff">已證明 {coverage.data.proven}</span>
        </span>}>
        <ErrorLine error={coverage.error} />
        {coverage.data && (
          <div className="px-3 pb-3">
            <div className="my-2 flex h-2 overflow-hidden rounded bg-ink-800" title="已證明 / 可組合 / 需補積木（代數範圍內）">
              <div className="bg-diff" style={{ width: `${(coverage.data.proven / coverage.data.in_scope) * 100}%` }} />
              <div className="bg-m1/50" style={{ width: `${((coverage.data.composable - coverage.data.proven) / coverage.data.in_scope) * 100}%` }} />
              <div className="bg-m2/40" style={{ width: `${((coverage.data.in_scope - coverage.data.composable) / coverage.data.in_scope) * 100}%` }} />
            </div>
            <p className="mb-2 text-[11px] text-ink-500">點一條規則 → 設為要取代 / 證明的對象。紙上判斷要靠「證明等價」變成實測。</p>
            {TIERS.map(([tier, label]) => {
              const rows = coverage.data!.rows.filter((r) => r.tier === tier)
              return (
                <div key={tier} className="mb-3">
                  <h3 className="mb-1 flex items-baseline gap-2 text-[12px] font-semibold text-ink-200">
                    {label} <span className="font-normal text-ink-500">{rows.length}</span>
                  </h3>
                  <ul className="space-y-0.5">
                    {rows.map((r) => (
                      <li key={r.coverage_id}>
                        <button onClick={() => pickBuiltin(r)} disabled={!r.builtin_id}
                          className={`w-full rounded px-2 py-1 text-left hover:bg-ink-850 ${target && target === r.builtin_id ? 'bg-ink-800 ring-1 ring-m1/50' : ''}`}>
                          <div className="flex items-center gap-2">
                            <span className="truncate font-mono text-[11px] text-ink-200">{r.coverage_id}</span>
                            <span className="ml-auto shrink-0"><VerdictBadge v={r.proof?.verdict} /></span>
                          </div>
                          {r.expr && <div className="truncate font-mono text-[10.5px] text-ink-500">{r.expr}</div>}
                          {r.needs.length > 0 && <div className="text-[10.5px] text-m2">缺 {r.needs.join('、')}</div>}
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              )
            })}
          </div>
        )}
      </Panel>

      {/* ------------------------------------------------ editor */}
      <div className="flex min-h-0 flex-col gap-3">
        <Panel title="積木編輯器（constraint 當資料）" className="min-h-0 flex-[3]" bodyClass="flex flex-col gap-2 p-3"
          actions={<>
            <Btn small tone="quiet" onClick={() => setText(JSON.stringify(TEMPLATE, null, 2))}>範本</Btn>
            <Btn small tone="primary" disabled={!analysis?.ok || save.isPending} onClick={() => save.mutate()}>
              {analysis?.duplicate_of ? '已有同義積木' : '存進積木庫'}
            </Btn>
          </>}>
          <textarea value={text} onChange={(e) => setText(e.target.value)} spellCheck={false}
            className={`${inputCls} min-h-0 flex-1 resize-none font-mono text-[12px] leading-relaxed`} />
          <div className="space-y-1 text-[11.5px]">
            {parsed.err && <p className="text-poly">JSON：{parsed.err}</p>}
            {analysis && (analysis.ok
              ? <p className="text-diff">✓ 靜態驗證通過</p>
              : analysis.errors.map((e, i) => <p key={i} className="font-mono text-poly">{e}</p>))}
            {analysis?.missing_primitives.length ? <p className="text-m2">缺少 primitive：{analysis.missing_primitives.join('、')}（存檔時會記進補積木佇列）</p> : null}
            {analysis?.duplicate_of && <p className="text-m0">語意上就是 <span className="font-mono">{analysis.duplicate_of}</span>（canonical form 相同），不會另存一份。</p>}
            {analysis?.canonical && <p className="break-all font-mono text-[11px] text-ink-400">canonical：{analysis.canonical}</p>}
            {save.data && <p className="text-ink-300">{save.data.saved ? `已存：${save.data.id}` : save.data.note}</p>}
            <ErrorLine error={save.error} />
          </div>
        </Panel>

        <Panel title="證明等價" className="min-h-0 flex-[2]" bodyClass="overflow-auto scroll-thin p-3"
          actions={<Btn small tone="primary" disabled={!inLibrary?.valid || !target || prove.isPending || job.data?.status === 'running'}
            onClick={() => prove.mutate()}>{job.data?.status === 'running' ? `證明中 ${job.data.done}/${job.data.total}` : '開始證明'}</Btn>}>
          <div className="mb-2 grid grid-cols-2 gap-2">
            <Field label="要取代的 built-in（左邊點選）">
              <input className={`${inputCls} font-mono`} value={target} onChange={(e) => setTarget(e.target.value)} placeholder="routing.prohibit_routing_to_left_cell_boundaries" />
            </Field>
            <Field label="測試 cells" hint="每個 cell 解三次：預設／關掉規則／換成積木">
              <input className={inputCls} value={cells} onChange={(e) => setCells(e.target.value)} />
            </Field>
          </div>
          {!inLibrary && specId && <p className="text-[11px] text-ink-500">先存進積木庫才能證明。</p>}
          <ErrorLine error={prove.error ?? job.data?.error} />
          {shownProof?.cells ? (
            <>
              <div className="mb-1 flex items-center gap-2 text-[12px]"><span className="text-ink-300">結果</span><VerdictBadge v={shownProof.verdict} /></div>
              <table className="w-full text-[11.5px]">
                <thead className="text-ink-500"><tr><th className="text-left font-normal">cell</th><th className="text-right font-normal">預設</th><th className="text-right font-normal">關掉規則（對照）</th><th className="text-right font-normal">換成積木</th><th /></tr></thead>
                <tbody className="font-mono">
                  {shownProof.cells.map((c) => (
                    <tr key={c.cell} className="border-t border-ink-800">
                      <td className="py-1 text-ink-200">{c.cell}</td>
                      <td className="text-right">{fmt(c.baseline.objective, 1)}</td>
                      <td className={`text-right ${c.control_differs ? 'text-m0' : 'text-ink-500'}`}>{fmt(c.control.objective, 1)}</td>
                      <td className={`text-right ${c.candidate_matches ? 'text-diff' : 'text-poly'}`}>{fmt(c.candidate.objective, 1)}</td>
                      <td className="pl-2 text-right">{c.candidate_matches ? '＝' : '≠'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="mt-2 text-[10.5px] text-ink-500">「測不出差異」＝對照組也一樣，這些 cell 分不出有沒有這條規則，要換更難的 cell 再證。objective 相等是必要條件，不是逐條邊相同的證明。</p>
            </>
          ) : <Empty>選一個積木和要取代的 built-in，按「開始證明」。</Empty>}
        </Panel>
      </div>

      {/* ------------------------------------------------ library + queue */}
      <div className="flex min-h-0 flex-col gap-3">
        <Panel title="代數積木庫" className="min-h-0 flex-[3]" bodyClass="overflow-auto scroll-thin">
          <ErrorLine error={blocks.error} />
          {blocks.data?.blocks.length === 0 && <Empty>還沒有積木。</Empty>}
          <ul>
            {blocks.data?.blocks.map((b) => (
              <li key={b.id}>
                <button onClick={() => load(b)} className={`w-full border-b border-ink-800 px-3 py-2 text-left hover:bg-ink-850 ${b.id === specId ? 'bg-ink-850' : ''}`}>
                  <div className="flex items-center gap-2">
                    <span className="truncate font-mono text-[12px] text-ink-100">{b.id}</span>
                    {!b.valid && <span className="text-[10.5px] text-poly">無效</span>}
                    <span className="ml-auto"><VerdictBadge v={b.proof?.verdict} /></span>
                  </div>
                  <div className="mt-0.5 text-[10.5px] text-ink-500">
                    {b.origin === 'engine' ? '引擎內建 spec' : `平台 · ${b.author ?? '?'}`} · {b.stage}
                    {b.replaces && <> · 取代 <span className="font-mono">{b.replaces.split('.').pop()}</span></>}
                    {b.proof && <> · {ago(b.proof.created_at)}</>}
                  </div>
                </button>
              </li>
            ))}
          </ul>
        </Panel>
        <Panel title="補積木佇列" className="min-h-0 flex-[2]" bodyClass="overflow-auto scroll-thin p-3">
          <p className="mb-2 text-[11px] text-ink-500">組不出來的需求會累積在這裡：擋住幾條 built-in（覆蓋率實驗）＋ agent／人實際要求過幾次。</p>
          <table className="w-full text-[11.5px]">
            <thead className="text-ink-500"><tr><th className="text-left font-normal">primitive</th><th className="text-right font-normal">擋住</th><th className="text-right font-normal">被要求</th></tr></thead>
            <tbody>
              {prims.data?.primitives.map((p) => (
                <tr key={p.primitive} className="border-t border-ink-800" title={p.blocks_builtins.join('\n')}>
                  <td className="py-1 font-mono">
                    <span className={p.implemented ? 'text-diff' : 'text-m2'}>{p.primitive}</span>
                    {p.implemented && <span className="ml-1 text-[10px] text-ink-500">已實作</span>}
                  </td>
                  <td className="text-right font-mono text-ink-300">{p.blocks_builtins.length}</td>
                  <td className="text-right font-mono text-ink-300">{p.requests}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
      </div>
    </div>
  )
}
