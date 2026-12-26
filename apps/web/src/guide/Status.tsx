/** 系統狀態: the data flywheel with live counts, the health checklist, recent promotions. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, post } from '../platform/api'
import type { PlaybookView } from './entry'
import { dataOf, useSoft } from './gapi'
import { GatePanel } from './GatePanel'
import { Icon } from './icons'
import { Btn, ErrorBox, H2, NotReady, Notice, Panel, Term, VerdictBadge, Waiting, type Verdict } from './kit'
import { useStore } from './journey'
import { OFFLINE, fmtNum } from './format'

const FLOW_NAMES: Record<string, string> = {
  F1: '操作：每一步都經過同一個入口', F2: '整理知識：工作結束後記下經驗', F3: '精確度門檻：驗證過才採用',
  F4: '簡報：把建議交給 AI', F5: '預測器訓練', F6: '預測器使用', F7: '微調本地 AI 模型', F8: '評估與晉升',
  F9: '實驗區結果匯入', F10: '開發區待辦', F11: '產生新資料', F12: '客戶設計保護', F13: '一致性檢查',
}

interface Flow {
  id: string; name?: string; count?: number; counts?: Record<string, unknown>; last_run?: number | string | null
  next_due?: string; available?: boolean; detail?: string
}
const COUNT_WORDS: Record<string, string> = {
  episodes: '工作紀錄', events: '步驟', open: '進行中', entries: '條目', counts_logged: '計數', cases: '案例',
  with_precision: '有精確度', probes: '探針', promotions: '晉升', shown: '給 AI 看過', cited: '被引用',
  versions: '版本', active_version: '使用中版本', active: '使用中', predictions_logged: '預測紀錄', eval_runs: '評估',
  imported_runs: '匯入', items: '待辦', explore_episodes: '自動探索', library_episodes: '元件庫', jobs_running: '執行中',
  confidential_episodes: '機密紀錄', confidential_entries: '機密條目', runs: '次數',
}
const total = (v: unknown): number | null => {
  if (typeof v === 'number') return v
  if (v && typeof v === 'object') return Object.values(v).reduce<number>((a, x) => a + (typeof x === 'number' ? x : 0), 0)
  return null
}
/** "集數 271、步驟 1,348": the top-level numbers of a flow, in words. */
function countSummary(counts?: Record<string, unknown>): string {
  if (!counts) return '—'
  const parts = Object.entries(counts)
    .map(([k, v]): string | null => {
      if (k === 'retrain' && v && typeof v === 'object') {
        const r = v as { new?: number; min_new?: number; due?: boolean }
        return r.due ? '可以重訓了' : typeof r.new === 'number' && typeof r.min_new === 'number' ? `新樣本 ${r.new}／${r.min_new}` : null
      }
      // Nested objects are only added up when their parts are counts of the same thing.
      if (v && typeof v === 'object' && !['entries', 'episodes'].includes(k)) return null
      const n = total(v)
      return n === null ? null : `${COUNT_WORDS[k] ?? k} ${fmtNum(n)}`
    })
    .filter((x): x is string => !!x)
    .slice(0, 3)
  return parts.join('、') || '—'
}
const flowNum = (flows: Flow[], id: string, ...path: string[]): unknown => {
  let v: unknown = flows.find((f) => f.id === id)?.counts
  for (const k of path) v = v && typeof v === 'object' ? (v as Record<string, unknown>)[k] : undefined
  return v
}
function flowsOf(d: unknown): Flow[] {
  if (!d || typeof d !== 'object') return []
  const o = d as Record<string, unknown>
  const src = (o.flows ?? o) as unknown
  if (Array.isArray(src)) return src.map((f) => ({ id: String(f.id ?? f.flow ?? f.name), ...f }))
  return Object.entries(src as Record<string, unknown>)
    .filter(([k, v]) => /^F\d+$/.test(k) && v && typeof v === 'object')
    .map(([k, v]) => ({ id: k, ...(v as object) }))
    .sort((a, b) => Number(a.id.slice(1)) - Number(b.id.slice(1)))
}

interface Health { name: string; ok: boolean | null; message: string; fix?: string; required?: boolean }
const HEALTH_NAMES: Record<string, string> = {
  db: '資料庫', engine: '排版引擎', solver: '求解器', ollama: '本機 AI（Ollama）', predictor: '預測器', knowledge: '知識庫',
  verifier: '驗證器', weights: '微調模型', experiments: '實驗區', flywheel: '飛輪排程',
}
function healthOf(d: unknown): { ready?: boolean; summary?: string; items: Health[] } {
  if (!d || typeof d !== 'object') return { items: [] }
  const o = d as Record<string, any>
  const src = o.components ?? o.checks ?? o
  const norm = (name: string, v: any): Health => ({
    name: v?.label ?? HEALTH_NAMES[name] ?? v?.name ?? name,
    required: v?.required !== false,
    ok: typeof v?.ok === 'boolean' ? v.ok : typeof v?.ready === 'boolean' ? v.ready
      : typeof v?.status === 'string' ? ['ok', 'ready', 'up', 'pass'].includes(v.status.toLowerCase()) : null,
    message: v?.message ?? v?.detail ?? '',
    fix: v?.fix ?? v?.hint ?? v?.fix_hint,
  })
  const items = Array.isArray(src) ? src.map((v: any) => norm(v?.name ?? v?.id ?? '', v))
    : Object.entries(src).filter(([, v]) => v && typeof v === 'object').map(([k, v]) => norm(k, v))
  return { ready: typeof o.ready === 'boolean' ? o.ready : undefined, summary: typeof o.summary === 'string' ? o.summary : undefined, items }
}

function ago(ts: unknown): string {
  const t = typeof ts === 'number' ? ts * (ts < 1e12 ? 1000 : 1) : typeof ts === 'string' ? Date.parse(ts) : NaN
  if (!Number.isFinite(t)) return '還沒跑過'
  const s = (Date.now() - t) / 1000
  if (s < 90) return '剛剛'
  if (s < 3600) return `${Math.round(s / 60)} 分鐘前`
  if (s < 86400) return `${Math.round(s / 3600)} 小時前`
  return `${Math.round(s / 86400)} 天前`
}

const pct = (v: number) => `${Math.round(v * 100)}%`
/** Why something was adopted or not, in plain words; the raw sentence when the shape is unknown. */
function reasonWords(p: any): string {
  const m = p.metrics ?? {}, raw = String(p.reason)
  if (/^migration/i.test(raw)) return '系統升級時，保留了最新的版本。'
  const mine = m.candidate?.pairwise_rank_acc
  if (p.kind === 'predictor' && typeof mine === 'number') {
    const old = m.active?.pairwise_rank_acc
    // Before the shared exam, the old version was judged by its own, easier test.
    const fair = !/recorded test metrics|may have trained/i.test(String(m.compared_on ?? ''))
    return [
      `考試是「哪個做法比較好」。它猜對 ${pct(mine)}。`,
      mine < 0.5 ? '比丟銅板（50%）還差。' : '',
      fair && typeof old === 'number' ? `第 ${m.active_version} 版考同一份，猜對 ${pct(old)}。` : '',
      fair ? '' : '那時沒有和舊版考同一份，不能直接比。',
    ].join('')
  }
  if (/^weights?$/.test(String(p.kind)) && m.success && typeof m.n === 'number') {
    return `考 ${m.n} 題：新模型成功 ${m.success.candidate} 題，原本的模型成功 ${m.success.base} 題。${m.n < 30 ? '題數很少，只能參考。' : ''}`
  }
  if (p.kind === 'knowledge' && typeof m.fired === 'number') {
    return `用過 ${m.fired} 次，對了 ${m.correct ?? 0} 次。系統的把握是 ${pct(m.precision_lb ?? 0)}，要 ${pct(m.min_precision ?? 0.8)} 以上才採用。`
  }
  return raw
}

// ------------------------------------------------------------ the diagram
function Node({ x, y, w = 236, title, count, unit, sub }: { x: number; y: number; w?: number; title: string; count?: number | string; unit?: string; sub: string }) {
  return (
    <g transform={`translate(${x - w / 2} ${y - 52})`}>
      <rect width={w} height={104} rx={20} fill="var(--color-card)" stroke="var(--color-line)" strokeWidth={2.5} />
      <text x={w / 2} y={31} textAnchor="middle" fontSize={22} fontWeight={700} fill="var(--color-text)">{title}</text>
      <text x={w / 2} y={66} textAnchor="middle" fontSize={26} fontWeight={700} fill="var(--color-text)">
        {count ?? '—'}<tspan fontSize={18} fill="var(--color-soft)">{unit ? ` ${unit}` : ''}</tspan>
      </text>
      <text x={w / 2} y={91} textAnchor="middle" fontSize={18} fill="var(--color-soft)">{sub}</text>
    </g>
  )
}

function Flywheel({ ops, solves, verified, entries, verifiedEntries, predictorV, weightsV, paused }: {
  ops?: number; solves?: number; verified?: number; entries?: number; verifiedEntries?: number
  predictorV?: number | string | null; weightsV?: string | null; paused: boolean
}) {
  const cx = 450, cy = 270, r = 190
  const arrow = (deg: number) => {
    const a = (deg * Math.PI) / 180
    const x = cx + r * Math.cos(a), y = cy + r * Math.sin(a)
    return <path d="M -9 -8 L 7 0 L -9 8 Z" transform={`translate(${x} ${y}) rotate(${deg + 90})`} fill="var(--color-soft)" />
  }
  const learn = [
    ['知識庫', entries != null ? `${fmtNum(entries)} 條${verifiedEntries != null ? `（${fmtNum(verifiedEntries)} 條通過門檻）` : ''}` : '—'],
    ['預測器', predictorV != null ? `第 ${predictorV} 版` : '還沒有'],
    ['微調模型', weightsV ?? '還沒準備好'],
  ]
  return (
    <>
    {/* Narrow windows: the ring would shrink to unreadable, so the same four steps come as a list. */}
    <ol className="g-stack !gap-2 md:hidden">
      {[['① 操作者', `${fmtNum(ops)} 筆紀錄`], ['② 求解', `${fmtNum(solves)} 次`], ['③ 驗證', `${fmtNum(verified)} 筆通過`]].map(([t, v]) => (
        <li key={t} className="rounded-2xl border-2 border-line bg-card px-4 py-3 t-body"><b>{t}</b>：{v}</li>
      ))}
      <li className="rounded-2xl border-2 border-line bg-card px-4 py-3 t-body">
        <b>④ 學習</b>
        {learn.map(([t, v]) => <span key={t} className="block">{t}：{v}</span>)}
      </li>
      <li className="px-4 t-body text-soft">再回到 ①。每做一次，就多一筆紀錄可以學。</li>
    </ol>
    <svg viewBox="0 0 900 560" className={`hidden w-full md:block ${paused ? 'fly-paused' : ''}`} role="img"
      aria-label={`資料飛輪：操作者 ${ops ?? '?'} 筆紀錄，求解 ${solves ?? '?'} 次，驗證通過 ${verified ?? '?'} 筆，知識條目 ${entries ?? '?'} 條，然後回到操作者。`}>
      <circle cx={cx} cy={cy} r={r} fill="none" stroke="var(--color-line)" strokeWidth={10} />
      {[-45, 45, 135, 225].map((d) => <g key={d}>{arrow(d)}</g>)}
      <g className="fly-spin" aria-hidden>
        {[0, 90, 180, 270].map((d) => {
          const a = ((d + 20) * Math.PI) / 180
          return <circle key={d} cx={cx + r * Math.cos(a)} cy={cy + r * Math.sin(a)} r={7} fill="var(--color-brand)" opacity={0.7} />
        })}
      </g>
      <Node x={cx} y={cy - r} title="① 操作者" count={fmtNum(ops)} unit="筆" sub="人、本機 AI、雲端 AI" />
      <Node x={cx + r + 40} y={cy} title="② 求解" count={fmtNum(solves)} unit="次" sub="電腦排版和接線" />
      <Node x={cx} y={cy + r} title="③ 驗證" count={fmtNum(verified)} unit="筆通過" sub="求解、結構、LVS" />
      <g transform={`translate(${cx - r - 250} ${cy - 132})`}>
        <rect width={286} height={264} rx={22} fill="var(--color-card)" stroke="var(--color-line)" strokeWidth={2.5} />
        <text x={143} y={35} textAnchor="middle" fontSize={22} fontWeight={700} fill="var(--color-text)">④ 學習</text>
        {learn.map(([t, v], i) => (
          <g key={t} transform={`translate(14 ${50 + i * 68})`}>
            <rect width={258} height={60} rx={12} fill="var(--color-paper)" stroke="var(--color-line-soft)" strokeWidth={2} />
            <text x={14} y={25} fontSize={18} fontWeight={700} fill="var(--color-text)">{t}</text>
            <text x={14} y={49} fontSize={18} fill="var(--color-soft)">{v}</text>
          </g>
        ))}
      </g>
      <text x={cx} y={cy - 6} textAnchor="middle" fontSize={20} fontWeight={700} fill="var(--color-text)">每做一次</text>
      <text x={cx} y={cy + 24} textAnchor="middle" fontSize={20} fontWeight={700} fill="var(--color-text)">就多一筆紀錄可以學</text>
    </svg>
    </>
  )
}

export function Status() {
  const { settings } = useStore()
  const qc = useQueryClient()
  const [paused, setPaused] = useState(settings.motion === 'off')
  const stats = useQuery({ queryKey: ['stats'], queryFn: api.stats, refetchInterval: 15000 })
  const predictor = useQuery({ queryKey: ['predictor'], queryFn: api.predictor, refetchInterval: 30000 })
  const flywheel = useSoft<unknown>(['flywheel'], '/flywheel/status', 10000)
  const health = useSoft<unknown>(['health-ready'], '/health/ready', 15000)
  const promotions = useSoft<unknown>(['promotions'], '/promotions', 30000)
  const weights = useSoft<any>(['weights'], '/weights', 30000)
  const check = useSoft<any>(['check'], '/check')
  // 「驗證過」 means past the precision gate, not status "active".
  const playbook = useSoft<PlaybookView>(['playbook-gate'], '/knowledge/playbook', 30000)
  const ping = useQuery({ queryKey: ['ping'], queryFn: api.ping, refetchInterval: 30000, retry: false })

  const s = stats.data
  const flows = flowsOf(dataOf(flywheel.data))
  const wheel = dataOf(flywheel.data) as { paused?: boolean; running?: boolean } | undefined
  const sum = (rows?: { n: number }[]) => rows?.reduce((a, r) => a + r.n, 0)
  const byStatus = (k: string) => s?.episodes_by_status?.find((r: { status: string }) => r.status === k)?.n
  const pb = s?.playbook as { status: string; n: number }[] | undefined
  const w = dataOf(weights.data)
  const activeW = w?.active_model ?? w?.active ?? w?.versions?.find?.((v: any) => v.status === 'active')
  const hl = healthOf(dataOf(health.data))
  const promoRaw = dataOf(promotions.data) as any
  const promos: any[] = Array.isArray(promoRaw) ? promoRaw : promoRaw?.promotions ?? []
  const ck = dataOf(check.data)

  const fallbackHealth: Health[] = [
    { name: '後端 API', ok: stats.isSuccess ? true : stats.isError ? false : null, message: stats.isSuccess ? '連得上。' : '連不上。', fix: '打開 PowerShell，到專案資料夾，執行 .\\scripts\\start.ps1' },
    { name: '本機 AI（Ollama）', ok: ping.data ? !!ping.data.reachable : null, message: ping.data?.reachable ? `可以用：${ping.data.model}` : '連不上。「AI 幫我做」現在不能用。「一鍵求解」可以用。', fix: '打開 Ollama，並下載模型。' },
    { name: '預測器', ok: predictor.data ? predictor.data.active_version != null : null, message: predictor.data?.active_version != null ? `第 ${predictor.data.active_version} 版在使用中。` : '還沒有訓練。', fix: '到「訓練」頁按「訓練預測器」。' },
  ]

  const head = (
    <>
      <h1 className="t-h1 font-bold">系統狀態</h1>
      <p className="mt-2 t-lead">系統有沒有在學習？哪裡需要修？都在這一頁。</p>
    </>
  )
  // The API is off: say that once, instead of five panels that each look unfinished.
  if ([health, flywheel, promotions, playbook].some((q) => q.data?.state === 'offline')) {
    return (
      <div className="mx-auto w-full max-w-[1200px] px-4 pb-16 pt-6 sm:px-6 lg:px-10 lg:pt-8">
        {head}
        <div className="mt-6"><ErrorBox error={OFFLINE} onRetry={() => qc.invalidateQueries()} /></div>
      </div>
    )
  }

  return (
    <div className="mx-auto w-full max-w-[1200px] px-4 pb-16 pt-6 sm:px-6 lg:px-10 lg:pt-8">
      {head}

      <Panel className="mt-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <H2 icon="refresh"><Term k="flywheel">資料飛輪</Term></H2>
          <div className="hidden md:block">
            <Btn size="sm" icon={paused ? 'play' : 'pause'} onClick={() => setPaused((p) => !p)} pressed={paused}>
              {paused ? '播放動畫' : '暫停動畫'}
            </Btn>
          </div>
        </div>
        <p className="mt-2 t-body text-soft">照順序看：①→②→③→④，再回到 ①。數字每 15 秒更新。</p>
        <div className="mx-auto mt-2 max-w-[900px]">
          <Flywheel paused={paused}
            ops={(flowNum(flows, 'F1', 'episodes') as number | undefined) ?? sum(s?.episodes_by_operator)} solves={s?.solves}
            verified={(flowNum(flows, 'F1', 'by_status', 'success') as number | undefined) ?? byStatus('success')}
            entries={total(flowNum(flows, 'F2', 'entries')) ?? sum(pb)}
            verifiedEntries={dataOf(playbook.data)?.entries.filter((e) => e.verified).length}
            predictorV={predictor.data?.active_version ?? null}
            weightsV={activeW ? `使用 ${String(activeW.name ?? activeW.version ?? activeW)}` : w ? '用原始模型' : null} />
        </div>
      </Panel>

      <div className="mt-6 grid gap-6 xl:grid-cols-2">
        <Panel>
          <H2 icon="checkCircle">健康檢查</H2>
          {health.isLoading ? <div className="mt-3"><Waiting>檢查中…</Waiting></div>
            : hl.items.length ? (
              <>
                {hl.ready !== undefined && (
                  <div className="mt-3 flex flex-wrap items-center gap-3">
                    <VerdictBadge big v={hl.ready ? 'pass' : 'fail'} word={hl.ready ? '可以用了' : '有地方要修'} />
                    {hl.summary && !/^(可以用了|有地方要修)[。]?$/.test(hl.summary) && <span className="t-body">{hl.summary}</span>}
                  </div>
                )}
                <HealthList items={hl.items} />
              </>
            ) : (
              <>
                <p className="mt-2 t-body text-soft">完整的健康檢查還沒準備好。先看簡易檢查：</p>
                <HealthList items={fallbackHealth} />
              </>
            )}
        </Panel>

        <Panel>
          <H2 icon="flag">最近採用了什麼</H2>
          <p className="mt-2 t-body text-soft">新的知識、預測器、模型，要過門檻才會被採用。</p>
          {promotions.isLoading ? <div className="mt-3"><Waiting>讀取中…</Waiting></div>
            : promotions.data?.state === 'missing' || promotions.data?.state === 'offline' ? <div className="mt-3"><NotReady what="採用紀錄" state={promotions.data?.state} onRetry={() => promotions.refetch()} /></div>
            : promos.length === 0 ? <p className="mt-3 t-body">還沒有任何決定。過了門檻，就會出現在這裡。</p>
            : (
              <ul className="mt-3">
                {promos.slice(0, 8).map((p, i) => {
                  const yes = /^(promot|accept|activ|pass|verified|approve)/i.test(String(p.decision))
                  // A model that passed its test is only 「採用」 once somebody switches it on.
                  const idle = yes && /^weights?$/.test(String(p.kind)) && !activeW
                  const word = idle ? '通過考試，還沒啟用' : yes ? '採用' : /demot/i.test(String(p.decision)) ? '退回' : '不採用'
                  return (
                    <li key={p.id ?? i} className="flex flex-col gap-1 border-b-2 border-line-soft py-3 last:border-b-0">
                      <div className="flex flex-wrap items-center gap-3">
                        <VerdictBadge v={idle ? 'wait' : yes ? 'pass' : 'fail'} word={word} />
                        <span className="t-body font-bold">{KIND[p.kind] ?? p.kind}{p.kind === 'predictor' ? `第 ${p.subject} 版` : `：${String(p.subject ?? '')}`}</span>
                        <span className="t-small text-soft">{ago(p.ts)}</span>
                      </div>
                      {p.reason && <p className="t-body text-soft">{reasonWords(p)}</p>}
                    </li>
                  )
                })}
              </ul>
            )}
        </Panel>
      </div>

      <Panel className="mt-6">
        <H2 icon="book">知識要過<Term k="precision">門檻</Term></H2>
        <div className="mt-4"><GatePanel /></div>
      </Panel>

      <Panel className="mt-6">
        <H2 icon="list">讓飛輪轉一圈</H2>
        <p className="mt-2 t-body">飛輪平常會自己轉。想馬上更新，就按「立即執行」。它會用這台電腦求解，要等幾分鐘。</p>
        <FlywheelControls paused={wheel?.paused === true} busy={wheel?.running === true} />
        {flywheel.data?.state === 'ok' && flows.length ? (
          <details className="mt-4">
            <summary className="flex min-h-[48px] cursor-pointer items-center t-body font-bold text-info underline">看每一條資料流（{flows.length} 條，給工程師看）</summary>
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[720px] border-collapse text-left t-body">
              <thead><tr className="border-b-2 border-line"><th className="whitespace-nowrap py-2 pr-4">代號</th><th className="py-2 pr-4">做什麼</th><th className="py-2 pr-4">數字</th><th className="whitespace-nowrap py-2 pr-4">上次</th><th className="py-2 pr-4">下次</th><th className="py-2">狀態</th></tr></thead>
              <tbody>
                {flows.map((f) => (
                  <tr key={f.id} className="border-b-2 border-line-soft align-top last:border-b-0">
                    <td className="py-2 pr-4 font-bold">{f.id}</td>
                    <td className="py-2 pr-4">{FLOW_NAMES[f.id] ?? f.name ?? f.detail ?? ''}</td>
                    <td className="py-2 pr-4">{typeof f.count === 'number' ? fmtNum(f.count) : countSummary(f.counts)}</td>
                    <td className="whitespace-nowrap py-2 pr-4">{ago(f.last_run)}</td>
                    <td className="py-2 pr-4 text-soft">{f.next_due ?? '—'}</td>
                    <td className="whitespace-nowrap py-2"><VerdictBadge v={(f.available === false ? 'none' : 'pass') as Verdict} word={f.available === false ? '還不能用' : '可以用'} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          </details>
        ) : flywheel.isLoading ? <div className="mt-3"><Waiting>讀取中…</Waiting></div>
          : <div className="mt-3"><NotReady what="資料流明細" state={flywheel.data?.state} onRetry={() => flywheel.refetch()} /></div>}
        {ck && (
          <div className="mt-5">
            <Notice tone={ck.ok === false ? 'warn' : 'ok'} title={ck.ok === false ? '一致性檢查：有地方不一致。' : '一致性檢查：資料都一致。'}>
              <p>這個檢查確認：紀錄可以重播、測試資料沒有被拿去訓練、客戶設計沒有外流。</p>
            </Notice>
          </div>
        )}
      </Panel>
    </div>
  )
}

const KIND: Record<string, string> = { entry: '知識條目', knowledge: '知識條目', playbook: '知識條目', predictor: '預測器', weights: '模型權重', weight: '模型權重' }

/** Run the flywheel's due stages now, or pause / resume its automatic runs. */
function FlywheelControls({ paused, busy }: { paused: boolean; busy: boolean }) {
  const qc = useQueryClient()
  const refresh = () => qc.invalidateQueries({ queryKey: ['soft'] })
  const tick = useMutation({ mutationFn: () => post<{ ran?: Record<string, { status: string; message?: string }> }>('/flywheel/tick', {}), onSettled: refresh })
  const toggle = useMutation({ mutationFn: () => post(paused ? '/flywheel/resume' : '/flywheel/pause', {}), onSettled: refresh })
  const ran = Object.entries(tick.data?.ran ?? {})
  return (
    <div className="mt-4 g-stack !gap-3">
      <div className="flex flex-wrap gap-3">
        <Btn icon="play" onClick={() => tick.mutate()} disabled={tick.isPending || busy}>{tick.isPending || busy ? '飛輪正在轉…' : '立即執行'}</Btn>
        <Btn tone="quiet" icon={paused ? 'refresh' : 'pause'} onClick={() => toggle.mutate()} disabled={toggle.isPending}>{paused ? '恢復自動執行' : '暫停自動執行'}</Btn>
      </div>
      {paused && <Notice tone="warn" title="自動執行已暫停。"><p>按「恢復自動執行」，飛輪就會再自己轉。</p></Notice>}
      {tick.isPending && <Waiting>正在轉。可以先去看別的頁，不會中斷。</Waiting>}
      {tick.isSuccess && (
        <Notice tone="ok" title="轉完了。">
          <ul>{ran.map(([k, v]) => <li key={k}>{STAGE_WORDS[k] ?? k}：{STAGE_STATUS[v.status] ?? v.status}{v.message ? `。${v.message}` : ''}</li>)}</ul>
        </Notice>
      )}
      <ErrorBox error={tick.error ?? toggle.error} />
    </div>
  )
}
const STAGE_WORDS: Record<string, string> = { precision: '知識門檻', predictor: '預測器', reflect: '整理經驗', check: '一致性檢查', weights: '微調模型' }
const STAGE_STATUS: Record<string, string> = { ok: '完成', done: '完成', skipped: '這次不用做', violation: '發現不一致', unavailable: '還不能用', error: '出錯了', failed: '出錯了' }

function HealthList({ items }: { items: Health[] }) {
  return (
    <ul className="mt-3">
      {items.map((h) => (
        <li key={h.name} className="flex flex-col gap-1 border-b-2 border-line-soft py-3 last:border-b-0">
          <div className="flex flex-wrap items-center gap-3">
            <VerdictBadge v={h.ok === null ? 'wait' : h.ok ? 'pass' : h.required === false ? 'wait' : 'fail'}
              word={h.ok === null ? '檢查中' : h.ok ? '正常' : h.required === false ? '可以先不用' : '要處理'} />
            <span className="t-body font-bold">{h.name}</span>
          </div>
          {h.message && <p className="t-body">{h.message}</p>}
          {h.ok === false && h.fix && (
            <p className="flex items-start gap-2 t-body text-text"><Icon name="hand" size={22} className="mt-1 text-brand" /><span><b>怎麼修：</b>{h.fix}</span></p>
          )}
        </li>
      ))}
    </ul>
  )
}
