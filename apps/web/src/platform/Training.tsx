import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, downloadUrl } from './api'
import { Btn, Empty, ErrorLine, Field, Panel, Stat, ago, fmt, inputCls } from './ui'

/** Implicit brain, data export, exploration, evaluation: the RL loop, one page. */
export function Training() {
  const stats = useQuery({ queryKey: ['stats'], queryFn: api.stats, refetchInterval: 5000 })
  const s = stats.data
  const count = (rows: { n: number }[] | undefined) => (rows ?? []).reduce((a, r) => a + r.n, 0)
  const byOp = Object.fromEntries((s?.episodes_by_operator ?? []).map((r: any) => [r.operator, r.n]))
  const pbActive = (s?.playbook ?? []).find((r: any) => r.status === 'active')?.n ?? 0
  return (
    <div className="h-full min-h-0 overflow-auto p-3 scroll-thin">
      <div className="mb-3">
        <h1 className="font-serif text-2xl font-medium text-ink-100">訓練與評估</h1>
        <p className="text-[13px] text-ink-400">每次操作都留下資料。資料拿來更新預測器和模型，目標是下一次做得更好。下面三塊，越右邊越需要資料與算力。</p>
      </div>
      {/* The answer first: is the local model becoming an expert? */}
      <div className="mb-3"><Evaluation /></div>
      <Panel className="mb-3" bodyClass="grid grid-cols-2 gap-4 p-3 sm:grid-cols-4 xl:grid-cols-7">
        <Stat label="episodes" value={fmt(count(s?.episodes_by_operator))} sub={`人 ${byOp.human ?? 0} · 老師 ${byOp.cloud_model ?? 0} · agent ${byOp.local_model ?? 0}`} />
        <Stat label="自動探索" value={fmt(byOp.auto_explore ?? 0)} />
        <Stat label="求解步數" value={fmt(s?.solves)} sub={`事件 ${fmt(s?.events)}`} />
        <Stat label="對話訊息" value={fmt(s?.messages)} />
        <Stat label="人推翻 agent" value={fmt(s?.overrides)} sub="最有價值的偏好資料" />
        <Stat label="常有效策略" value={fmt(pbActive)} sub={`全部 ${count(s?.playbook)}`} />
        <Stat label="模型缺口" value={fmt(s?.model_gaps)} />
      </Panel>
      {/* The three layers of the loop, cheapest first, each over the panel that drives it. */}
      <div className="grid gap-3 lg:grid-cols-3">
        <LoopLayer title="Context 層" state="運作中"
          text="每個 episode 結束就增量更新 playbook 與案例，不動權重。下一個 agent 立刻讀得到。" />
        <LoopLayer title="推薦層" state="依資料量"
          text="動作效果預測器排序候選動作，agent 以 ε 機率刻意嘗試非最佳動作（探索）。" />
        <LoopLayer title="權重層" state="匯出就緒"
          text="SFT / DPO 資料集與 Agent Lightning 任務集。訓練在 Linux＋GPU 上跑，回來 ollama create 新模型。" />
        <Explore />
        <Predictor />
        <Datasets />
        <div className="lg:col-span-3"><Jobs /></div>
      </div>
    </div>
  )
}

function LoopLayer({ title, text, state }: { title: string; text: string; state: string }) {
  return (
    <div className="px-1 pt-1">
      <div className="flex items-baseline gap-2">
        <h2 className="text-sm font-semibold text-ink-100">{title}</h2>
        <span className="text-xs text-ink-400">{state}</span>
      </div>
      <p className="mt-0.5 text-[13px] leading-relaxed text-ink-400">{text}</p>
    </div>
  )
}

/**
 * How the version in use did on episodes nobody trained on. Its own `metrics` are not that:
 * versions from before the shared exam graded themselves on data they had seen.
 */
function examScore(versions: any[], activeNo: unknown): number | null {
  for (const v of versions) {   // newest first
    const ev = v.eval ?? {}
    if (ev.active_version === activeNo && /held-out/.test(ev.compared_on ?? '') && !/recorded|may have trained/.test(ev.compared_on)) {
      return ev.active?.pairwise_rank_acc ?? null
    }
    if (v.version === activeNo) return v.metrics?.holdout_samples ? v.metrics.pairwise_rank_acc ?? null : null
  }
  return null
}

function Predictor() {
  const qc = useQueryClient()
  const info = useQuery({ queryKey: ['predictor'], queryFn: api.predictor })
  const train = useMutation({ mutationFn: api.train, onSuccess: () => qc.invalidateQueries({ queryKey: ['predictor'] }) })
  // The active version is the one in use -- not necessarily the newest (a rejected candidate is newer).
  const versions: any[] = info.data?.versions ?? []
  const activeNo = info.data?.active_version ?? info.data?.active?.version ?? info.data?.active
  const active = versions.find((v) => v.active === true || v.status === 'active')
    ?? versions.find((v) => v.version === activeNo)
  const STATUS: Record<string, string> = { active: '使用中', candidate: '候選', rejected: '沒過門檻', retired: '已退役', promoted: '使用中' }
  const t = train.data as { version?: number; status?: string; reason?: string; trained?: boolean; note?: string; samples?: number } | undefined
  const exam = examScore(versions, activeNo)
  const trainLine = !t ? null
    : t.status === 'rejected' ? `候選 v${t.version} 沒有通過門檻，沒有啟用：${t.reason ?? ''}`
    : t.status === 'active' || t.status === 'promoted' ? `新版本 v${t.version} 通過門檻，已啟用。${t.reason ?? ''}`
    : t.status === 'candidate' ? `候選 v${t.version} 訓練好了，還在等評估。${t.reason ?? ''}`
    : t.status ? `v${t.version ?? '?'}：${STATUS[t.status] ?? t.status}。${t.reason ?? ''}`
    : t.trained ? `已訓練 v${t.version}` : (t.note ?? t.reason ?? '')
  return (
    <Panel title="動作效果預測器" actions={<Btn small tone="primary" onClick={() => train.mutate()} disabled={train.isPending}>{train.isPending ? '訓練中…' : '訓練新版本'}</Btn>}
      bodyClass="p-3 space-y-2 text-[13px]">
      <p className="text-ink-400">(狀態, 動作, 參數) → P(可行)、預期相對 Δobjective。少於 {info.data?.min_samples ?? '?'} 筆樣本時用各動作的經驗平均。</p>
      <div className="grid grid-cols-3 gap-3">
        <Stat label="使用中的版本" value={activeNo != null && typeof activeNo !== 'object' ? `v${activeNo}` : '—'} />
        <Stat label="樣本" value={fmt(active?.samples)} />
        <Stat label="考試猜對" value={exam == null ? '還沒考' : `${fmt(exam * 100, 0)}%`} sub="丟銅板是 50%" />
      </div>
      <p className="text-ink-300">
        {exam == null ? '使用中的版本，還沒有考過沒看過的題目。所以現在不知道它準不準。'
          : exam < 0.5 ? '這個分數比丟銅板還差。它現在還猜不準，AI 只能拿來參考。'
          : '考的是它沒看過的題目：兩個做法，哪個比較好。'}
      </p>
      {versions.length > 0 && (
        <p className="text-ink-400">
          最近的版本：{versions.slice(0, 4).map((v) => `v${v.version} ${STATUS[v.status] ?? v.status ?? ''}`).join('、')}
        </p>
      )}
      {trainLine && <p className={t?.status === 'rejected' ? 'text-m0' : 'text-ink-300'}>{trainLine}{t?.samples != null ? `（樣本 ${t.samples}）` : ''}</p>}
      <ErrorLine error={train.error} />
    </Panel>
  )
}

function Explore() {
  const qc = useQueryClient()
  const [cells, setCells] = useState('INV_X1, INV_X2, NAND2_X1, NOR2_X1, BUF_X1')
  const [n, setN] = useState(6)
  const go = useMutation({
    mutationFn: () => api.explore({ cells: cells.split(/[\s,]+/).filter(Boolean), episodes: n }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['jobs'] }),
  })
  return (
    <Panel title="自動探索（冷啟動資料）" bodyClass="p-3 space-y-2">
      <p className="text-[13px] text-ink-400">擾動 cell（縮時限、關 dummy、改成本權重…），用高 ε 策略系統性嘗試動作組合，失敗也收。</p>
      <Field label="cells"><input className={inputCls} value={cells} onChange={(e) => setCells(e.target.value)} /></Field>
      <Field label="episode 數"><input type="number" min={1} max={500} className={inputCls} value={n} onChange={(e) => setN(Number(e.target.value))} /></Field>
      <Btn tone="primary" onClick={() => go.mutate()} disabled={go.isPending}>開始探索</Btn>
      <ErrorLine error={go.error} />
    </Panel>
  )
}

function Datasets() {
  const qc = useQueryClient()
  const sum = useQuery({ queryKey: ['dsum'], queryFn: api.datasetSummary, refetchInterval: 10000 })
  const exp = useQuery({ queryKey: ['exports'], queryFn: api.exports })
  const go = useMutation({ mutationFn: (k: string) => api.exportDataset(k), onSuccess: () => qc.invalidateQueries({ queryKey: ['exports'] }) })
  return (
    <Panel title="蒸餾資料集" bodyClass="p-3 space-y-2 text-[13px]">
      <div className="grid grid-cols-3 gap-3">
        <Stat label="SFT 軌跡" value={fmt(sum.data?.sft)} sub="驗證通過的成功 episode" />
        <Stat label="DPO 偏好對" value={fmt(sum.data?.dpo)} sub="推翻＋同狀態成敗對" />
        <Stat label="AGL 任務" value={fmt(sum.data?.agl_tasks)} />
      </div>
      <div className="flex flex-wrap gap-1.5">
        {[['sft', 'SFT JSONL'], ['dpo', 'DPO JSONL'], ['agl', 'Agent Lightning 任務'], ['parquet', 'Parquet（DuckDB）']].map(([k, l]) => (
          <Btn key={k} small onClick={() => go.mutate(k)} disabled={go.isPending}>{l}</Btn>
        ))}
      </div>
      {go.data && <p className="font-mono text-xs text-ink-300">{go.data.path}{go.data.records != null && ` · ${go.data.records} 筆`}</p>}
      <ul className="space-y-0.5">
        {exp.data?.exports.slice(0, 5).map((e) => (
          <li key={e.name}><a className="font-mono text-xs text-accent hover:underline" href={downloadUrl(e.name)}>{e.name}</a>
            <span className="ml-2 text-xs text-ink-500">{(e.size / 1024).toFixed(1)} KB · {ago(e.mtime)}</span></li>
        ))}
      </ul>
    </Panel>
  )
}

function Evaluation() {
  const qc = useQueryClient()
  const ts = useQuery({ queryKey: ['testset'], queryFn: api.evalTestset })
  const hist = useQuery({ queryKey: ['evalhist'], queryFn: api.evalHistory, refetchInterval: 8000 })
  const go = useMutation({ mutationFn: (v: string) => api.evaluate(v), onSuccess: () => qc.invalidateQueries({ queryKey: ['jobs'] }) })
  return (
    <Panel title="固定測試集評估：地端模型有沒有變成專家" bodyClass="grid gap-4 p-3 text-[13px] lg:grid-cols-[18rem_minmax(0,1fr)]">
      <div className="space-y-2">
        <p className="text-ink-400">測試集（{ts.data?.tasks.length ?? 0} 題，不進訓練）：{ts.data?.tasks.map((t) => t.cell).join('、')}</p>
        <div className="space-y-1.5">
          {Object.entries(ts.data?.variants ?? {}).map(([k, d]) => (
            <div key={k} className="flex items-center gap-2">
              <Btn small onClick={() => go.mutate(k)} disabled={go.isPending}>跑</Btn>
              <span className="font-mono text-ink-200">{k}</span><span className="text-ink-500">{d}</span>
            </div>
          ))}
        </div>
        <ErrorLine error={go.error} />
      </div>
      <div className="min-w-0 overflow-auto">
        {hist.data?.runs.length ? (
          <table className="w-full">
            <thead className="text-left text-xs text-ink-500"><tr>{['時間', '變體', '狀態', '驗證通過率', '平均步數', '每步平均改善'].map((h, i) => <th key={h} className={`whitespace-nowrap pb-1 pr-3 font-normal ${i >= 3 ? 'text-right' : ''}`}>{h}</th>)}</tr></thead>
            <tbody>
              {hist.data.runs.map((r) => (
                <tr key={r.id} className={`h-9 whitespace-nowrap border-t border-ink-800 ${r.status === 'aborted' ? 'opacity-45' : ''}`}>
                  <td className="pr-3 text-ink-500">{ago(r.created_at)}</td>
                  <td className="pr-3 font-mono text-ink-100">{r.variant}</td>
                  <td className="pr-3 text-ink-400">{r.status === 'aborted' ? '作廢' : r.status}</td>
                  <td className="pr-3 text-right text-ink-100">{r.summary.verifier_pass_rate == null ? '—' : `${fmt(r.summary.verifier_pass_rate * 100, 0)}%`}</td>
                  <td className="pr-3 text-right text-ink-300">{fmt(r.summary.avg_steps)}</td>
                  <td className="pr-3 text-right text-ink-300">{r.summary.avg_improvement_per_step == null ? '—' : `${fmt(r.summary.avg_improvement_per_step * 100, 3)}%`}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <Empty>還沒有評估紀錄。先跑 scripted 當基準，再跑 llm_pure → llm_explicit → llm_both 比較。</Empty>}
      </div>
    </Panel>
  )
}

export function Jobs() {
  const qc = useQueryClient()
  const jobs = useQuery({ queryKey: ['jobs'], queryFn: api.jobs, refetchInterval: 3000 })
  const stop = useMutation({ mutationFn: (id: string) => api.stopJob(id), onSuccess: () => qc.invalidateQueries({ queryKey: ['jobs'] }) })
  return (
    <Panel title="背景工作" bodyClass="overflow-auto scroll-thin max-h-72">
      {jobs.data?.jobs.length ? (
        <ul className="divide-y divide-ink-800 text-[13px]">
          {jobs.data.jobs.map((j) => (
            <li key={j.id} className="px-3 py-2">
              <div className="flex items-center gap-3">
                <span className="font-mono text-ink-200">{j.kind}</span>
                <span className="hidden text-ink-500 md:inline">{j.id}</span>
                <div className="hidden h-1.5 w-40 overflow-hidden rounded bg-ink-800 sm:block"><div className="h-full bg-accent" style={{ width: `${(j.done / Math.max(1, j.total)) * 100}%` }} /></div>
                <span className="text-ink-400">{j.done}/{j.total}</span>
                <span className={j.status === 'error' ? 'text-poly' : j.status === 'running' ? 'text-accent' : 'text-ink-400'}>{j.status}</span>
                {j.status === 'running' && <Btn small tone="danger" onClick={() => stop.mutate(j.id)}>停止</Btn>}
              </div>
              {j.error && <p className="text-poly">{j.error}</p>}
              {j.log.length > 0 && <p className="truncate font-mono text-xs text-ink-500">{j.log.at(-1)}</p>}
            </li>
          ))}
        </ul>
      ) : <Empty>沒有背景工作。</Empty>}
    </Panel>
  )
}
