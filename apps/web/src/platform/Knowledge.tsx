import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { api, type PlaybookEntry } from './api'
import { openRow } from './keys'
import { Btn, Empty, ErrorLine, Panel, SubTabs, ago, fmt, inputCls } from './ui'

type Tab = 'search' | 'playbook' | 'rules' | 'wiki' | 'cases' | 'gaps'

/** The explicit brain: what the platform knows, why, and who can correct it. */
export function Knowledge() {
  const [tab, setTab] = useState<Tab>('search')
  return (
    <div className="flex h-full min-h-0 flex-col p-3">
      <div className="mb-3 flex items-end justify-between gap-4">
        <div>
          <h1 className="font-serif text-2xl font-medium text-ink-100">知識庫</h1>
          <p className="text-[13px] text-ink-400">系統學到的建議。每一條都看得到來源。</p>
        </div>
        <LintButton />
      </div>
      <SubTabs value={tab} onChange={setTab} items={[
        ['search', '檢索'], ['playbook', 'Playbook'], ['rules', '規則與積木'], ['wiki', 'Wiki'], ['cases', '案例'], ['gaps', '模型缺口'],
      ]} />
      <div className="mt-3 min-h-0 flex-1">
        {tab === 'search' && <Search />}
        {tab === 'playbook' && <Playbook />}
        {tab === 'rules' && <Rules />}
        {tab === 'wiki' && <Wiki />}
        {tab === 'cases' && <Cases />}
        {tab === 'gaps' && <Gaps />}
      </div>
    </div>
  )
}

function LintButton() {
  const qc = useQueryClient()
  const lint = useMutation({ mutationFn: api.lint, onSuccess: () => qc.invalidateQueries({ queryKey: ['playbook'] }) })
  return (
    <div className="text-right text-xs text-ink-400">
      <Btn onClick={() => lint.mutate()} disabled={lint.isPending}>{lint.isPending ? '體檢中…' : '知識體檢（lint）'}</Btn>
      {lint.data && <div className="mt-1">掃了 {lint.data.episodes_scanned} 個 episode、{lint.data.entries} 條策略，標記 {lint.data.flagged.length} 條</div>}
    </div>
  )
}

function Search() {
  const [q, setQ] = useState('')
  const [submitted, setSubmitted] = useState('')
  const res = useQuery({ queryKey: ['ksearch', submitted], queryFn: () => api.search(submitted), enabled: !!submitted })
  return (
    <div className="grid h-full min-h-0 grid-cols-[minmax(0,1fr)] gap-3">
      <Panel bodyClass="p-3 overflow-auto scroll-thin">
        <form className="mb-3 flex max-w-2xl gap-2" onSubmit={(e) => { e.preventDefault(); setSubmitted(q) }}>
          <input className={inputCls} value={q} onChange={(e) => setQ(e.target.value)}
            placeholder="例如：diffusion break、via cost、M2 擁擠、placement.diffusion_alignment" />
          <Btn type="submit" tone="primary">搜尋</Btn>
        </form>
        {!submitted && <p className="text-[13px] text-ink-500">搜尋範圍：規則、積木、wiki 頁、playbook 條目。agent 用的是同一個查詢（query_knowledge）。</p>}
        <ul className="max-w-3xl space-y-2">
          {res.data?.hits.map((h: any) => (
            <li key={h.doc_id} className="rounded border border-ink-800 px-3 py-2">
              <div className="flex items-center gap-2 text-[13px]">
                <span className="rounded border border-ink-700 px-1 text-xs text-ink-400">{{ rule: '規則', wiki: 'wiki', playbook: 'playbook' }[h.kind as string] ?? h.kind}</span>
                <span className="font-medium text-ink-100">{h.title}</span>
                <span className="ml-auto font-mono text-xs text-ink-500">{h.doc_id}</span>
              </div>
              <p className="mt-1 text-[11.5px] text-ink-400">{h.snippet}</p>
            </li>
          ))}
          {res.data && !res.data.hits.length && <li className="text-[13px] text-ink-500">沒有結果。關鍵字至少三個字元（trigram 索引）。</li>}
        </ul>
      </Panel>
    </div>
  )
}

const STATUS_LABEL: Record<string, string> = { candidate: '候選', active: '常有效', avoid: '避免', retired: '停用' }

function Playbook() {
  const qc = useQueryClient()
  const pb = useQuery({ queryKey: ['playbook'], queryFn: api.playbook })
  const [sel, setSel] = useState<PlaybookEntry | null>(null)
  const [advice, setAdvice] = useState('')
  useEffect(() => setAdvice(sel?.advice ?? ''), [sel])
  const edit = useMutation({
    mutationFn: (b: { advice?: string; status?: string }) => api.editEntry(sel!.id, b),
    onSuccess: (e) => { setSel(e); qc.invalidateQueries({ queryKey: ['playbook'] }) },
  })
  const entries = pb.data?.entries ?? []
  return (
    <div className="grid h-full min-h-0 grid-rows-2 gap-3 lg:grid-rows-1 lg:grid-cols-[minmax(0,1fr)_24rem]">
      <Panel title={`策略條目（${entries.length}）`} actions={<span className="text-xs text-ink-500">通過門檻 {entries.filter((e) => e.verified).length} 條（用過 ≥ {pb.data?.gate?.min_support ?? 5} 次，精確度下界 ≥ {Math.round((pb.data?.gate?.min_precision ?? 0.8) * 100)}%）</span>}
        bodyClass="overflow-auto scroll-thin">
        {entries.length ? (
          <table className="w-full text-[13px]">
            <thead className="sticky top-0 bg-ink-900 text-left text-xs text-ink-500">
              <tr>{['動作與條件', '有效 / 有害 / 無效', '精確度下界', '狀態'].map((h) => <th key={h} className="whitespace-nowrap px-3 py-2 font-normal">{h}</th>)}</tr>
            </thead>
            <tbody>
              {entries.map((e) => {
                const total = e.helpful + e.harmful + e.neutral || 1
                return (
                  <tr key={e.id} {...openRow(() => setSel(e))} className={`cursor-pointer border-t border-ink-800 hover:bg-ink-850/70 ${sel?.id === e.id ? 'bg-accent/[0.08]' : ''}`}>
                    <td className="max-w-0 px-3 py-2">
                      {e.kind === 'insight'
                        ? <div className="truncate text-ink-100" title={e.advice}><span className="mr-1.5 rounded bg-accent/15 px-1 text-[11px] text-accent">洞見</span>{e.advice}</div>
                        : <div className="truncate font-mono text-ink-100" title={e.action ?? ''}>{e.action}</div>}
                      <div className="truncate text-xs text-ink-500" title={e.condition_text.join('；')}>
                        <span className="font-mono text-ink-600">{e.id}</span> · {e.condition_text.join('；')}
                      </div>
                    </td>
                    <td className="w-36 whitespace-nowrap px-3">
                      <div className="flex h-1.5 w-28 overflow-hidden rounded bg-ink-800">
                        <span className="bg-diff" style={{ width: `${(e.helpful / total) * 100}%` }} />
                        <span className="bg-poly" style={{ width: `${(e.harmful / total) * 100}%` }} />
                      </div>
                      <span className="text-xs text-ink-500">{e.helpful} / {e.harmful} / {e.neutral}</span>
                    </td>
                    <td className="whitespace-nowrap px-3 text-ink-300">
                      {typeof e.precision_lb === 'number' ? `${Math.round(e.precision_lb * 100)}%` : '—'}{e.verified && <span className="ml-1 text-diff">✓ 通過</span>}
                    </td>
                    <td className={`whitespace-nowrap px-3 ${e.status === 'active' ? 'text-diff' : e.status === 'avoid' ? 'text-poly' : 'text-ink-400'}`}>
                      {STATUS_LABEL[e.status] ?? e.status}{e.lint_note && <span className="ml-1 text-m0" title={e.lint_note}>⚑</span>}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        ) : <Empty>還沒有策略。每個 episode 結束時，反思模組會比對每一步的 Δ，新增或累計條目。</Empty>}
      </Panel>
      <Panel title={sel ? sel.id : '條目'} bodyClass="space-y-3 p-3 overflow-auto scroll-thin">
        {sel ? (
          <>
            <div className="text-[13px] text-ink-300">當 <b className="text-ink-100">{sel.condition_text.join('、')}</b></div>
            {sel.kind === 'insight'
              ? <div className="text-xs text-ink-400">反思器整理出的洞見（{sel.source}）。計數來自 agent 用了它之後、驗證器認可的結果。</div>
              : <div className="font-mono text-[13px] text-ink-100">{sel.action}</div>}
            <div>
              <div className="mb-1 text-xs text-ink-400">建議（人可以改寫；計數由系統維護）</div>
              <textarea className={`${inputCls} h-20`} value={advice} onChange={(e) => setAdvice(e.target.value)} />
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                <Btn small tone="primary" onClick={() => edit.mutate({ advice })} disabled={advice === sel.advice}>儲存建議</Btn>
                {['active', 'avoid', 'candidate', 'retired'].map((s) => (
                  <Btn key={s} small tone="quiet" disabled={sel.status === s} onClick={() => edit.mutate({ status: s })}>設為{STATUS_LABEL[s]}</Btn>
                ))}
              </div>
              <ErrorLine error={edit.error} />
            </div>
            {sel.lint_note && <p className="rounded border border-m0/40 px-2 py-1 text-xs text-m0">{sel.lint_note}</p>}
            <div className="text-xs text-ink-500">來源 {sel.source} · 學自引擎 {sel.applies_to.engine ?? '?'} · 更新 {ago(sel.updated_at)}</div>
            <div>
              <div className="mb-1 text-xs text-ink-400">證據（最近 20 筆）</div>
              <ul className="space-y-0.5 font-mono text-xs">
                {sel.evidence.map((ev, i) => (
                  <li key={i} className={ev.verdict === 'helpful' ? 'text-diff' : ev.verdict === 'harmful' ? 'text-poly' : 'text-ink-500'}>
                    {ev.episode} #{ev.seq} {ev.verdict}
                  </li>
                ))}
              </ul>
            </div>
          </>
        ) : <Empty>點一條策略看證據、改寫或升降級。</Empty>}
      </Panel>
    </div>
  )
}

function Rules() {
  const rules = useQuery({ queryKey: ['rules'], queryFn: api.rules })
  const [filter, setFilter] = useState('')
  const list = (rules.data?.rules ?? []).filter((r) => !filter || r.id.includes(filter) || r.description.toLowerCase().includes(filter.toLowerCase()))
  return (
    <div className="grid h-full min-h-0 grid-rows-2 gap-3 lg:grid-rows-1 lg:grid-cols-[minmax(0,1fr)_22rem]">
      <Panel title={`引擎內建規則（${rules.data?.rules.length ?? 0}）`} actions={<input className={`${inputCls} w-48`} placeholder="篩選" value={filter} onChange={(e) => setFilter(e.target.value)} />}
        bodyClass="overflow-auto scroll-thin">
        <ul className="divide-y divide-ink-800">
          {list.map((r) => (
            <li key={r.id} className="px-3 py-1.5 text-[13px]">
              <span className="font-mono text-ink-100">{r.id}</span>
              <p className="text-[11.5px] text-ink-400">{r.description || '（沒有說明）'}</p>
            </li>
          ))}
        </ul>
      </Panel>
      <Panel title={`積木（constraint blocks，${rules.data?.blocks.length ?? 0}）`} bodyClass="overflow-auto scroll-thin p-3 space-y-2">
        <p className="text-xs text-ink-500">開發區匯出的 artifact 會自動出現在這裡，可以用 add_block 掛到任何 episode。組不出來的規則就回開發區補積木。</p>
        {rules.data?.blocks.map((b) => (
          <div key={b.id} className="rounded border border-ink-800 px-2.5 py-1.5 text-[13px]">
            <div className="flex items-center gap-2"><span className="font-mono text-ink-100">{b.id}</span><span className="text-xs text-ink-500">{b.stage}</span></div>
            <p className="text-xs text-ink-400">{b.description}</p>
            <p className="text-xs text-ink-500">{b.origin}</p>
          </div>
        ))}
      </Panel>
    </div>
  )
}

function Wiki() {
  const qc = useQueryClient()
  const tree = useQuery({ queryKey: ['wiki'], queryFn: api.wiki })
  const [path, setPath] = useState('index.md')
  const page = useQuery({ queryKey: ['page', path], queryFn: () => api.page(path) })
  const [draft, setDraft] = useState<string | null>(null)
  useEffect(() => setDraft(null), [path])
  const save = useMutation({
    mutationFn: () => api.savePage(path, draft ?? ''),
    onSuccess: () => { setDraft(null); qc.invalidateQueries({ queryKey: ['page', path] }) },
  })
  const groups: Record<string, string[]> = {}
  for (const p of tree.data?.pages ?? []) {
    const g = p.path.includes('/') ? p.path.split('/')[0] : '·'
    ;(groups[g] ??= []).push(p.path)
  }
  return (
    <div className="grid h-full min-h-0 grid-rows-2 gap-3 lg:grid-rows-1 lg:grid-cols-[16rem_minmax(0,1fr)]">
      <Panel title="頁面" bodyClass="overflow-auto scroll-thin p-2 text-[13px]">
        {Object.entries(groups).map(([g, pages]) => (
          <details key={g} open={g === '·' || g === 'actions' || g === 'patterns'} className="mb-1">
            <summary className="cursor-pointer py-0.5 text-ink-400">{g === '·' ? '根目錄' : g}（{pages.length}）</summary>
            {pages.map((p) => (
              <button key={p} onClick={() => setPath(p)}
                className={`block w-full truncate rounded px-2 py-0.5 text-left font-mono text-xs ${path === p ? 'bg-ink-800 text-ink-100' : 'text-ink-300 hover:bg-ink-850'}`}>
                {p.split('/').at(-1)}
              </button>
            ))}
          </details>
        ))}
      </Panel>
      <Panel title={<span className="font-mono">{path}</span>} bodyClass="flex min-h-0 flex-col p-3"
        actions={draft === null
          ? <Btn small onClick={() => setDraft(page.data ?? '')}>編輯</Btn>
          : <><Btn small tone="primary" onClick={() => save.mutate()}>儲存</Btn><Btn small tone="quiet" onClick={() => setDraft(null)}>取消</Btn></>}>
        {draft === null ? (
          <pre className="prose-page min-h-0 flex-1 overflow-auto whitespace-pre-wrap text-[13px] text-ink-200 scroll-thin">{page.data ?? '…'}</pre>
        ) : (
          <>
            <textarea className={`${inputCls} min-h-0 flex-1 font-mono text-[12px]`} value={draft} onChange={(e) => setDraft(e.target.value)} />
            <p className="mt-1 text-xs text-ink-500">auto 區塊由系統重算，儲存時會保留系統版本；其他內容歸你。</p>
          </>
        )}
        <ErrorLine error={save.error} />
      </Panel>
    </div>
  )
}

function Cases() {
  const cases = useQuery({ queryKey: ['cases'], queryFn: api.cases })
  return (
    <Panel title="案例庫（以狀態向量做相似度檢索）" className="h-full" bodyClass="overflow-auto scroll-thin">
      {cases.data?.cases.length ? (
        <table className="w-full text-[13px]">
          <thead className="sticky top-0 bg-ink-900 text-left text-xs text-ink-500">
            <tr>{['Episode', 'Cell', '結果', '改善', '做了什麼'].map((h) => <th key={h} className="px-3 py-2 font-normal">{h}</th>)}</tr>
          </thead>
          <tbody>
            {cases.data.cases.map((c) => (
              <tr key={c.episode_id} className="border-t border-ink-800 align-top">
                <td className="px-3 py-1.5 font-mono text-ink-400">{c.episode_id}</td>
                <td className="px-3 text-ink-100">{c.cell}</td>
                <td className="px-3 text-ink-300">{c.outcome}</td>
                <td className="px-3 text-ink-200">{c.improvement == null ? '—' : `${fmt(c.improvement * 100, 1)}%`}</td>
                <td className="px-3 font-mono text-xs text-ink-400">{c.actions.join(' → ')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : <Empty>episode 結束後會自動存成案例。</Empty>}
    </Panel>
  )
}

function Gaps() {
  const gaps = useQuery({ queryKey: ['gaps'], queryFn: api.gaps })
  return (
    <Panel title="模型缺口：驗證器抓到、但 CP-SAT 模型沒擋住的違規" className="h-full" bodyClass="overflow-auto scroll-thin">
      {gaps.data?.gaps.length ? (
        <ul className="divide-y divide-ink-800 text-[13px]">
          {gaps.data.gaps.map((g) => (
            <li key={g.id} className="px-3 py-1.5">
              <span className="font-mono text-ink-400">{g.episode_id} #{g.event_id}</span>
              <span className="ml-2 text-poly">{g.kind}</span>
              <span className="ml-2 text-ink-200">{g.detail}</span>
            </li>
          ))}
        </ul>
      ) : <Empty>目前沒有缺口。有缺口時，帶著它回開發區補一個積木。</Empty>}
    </Panel>
  )
}
