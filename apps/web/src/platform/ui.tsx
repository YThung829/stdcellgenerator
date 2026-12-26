import type { ReactNode } from 'react'
import type { Operator, StepResult } from './api'

export function Panel({ title, actions, children, className = '', bodyClass = '' }: {
  title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; bodyClass?: string
}) {
  return (
    <section className={`flex min-h-0 flex-col rounded-[var(--radius-panel)] border border-ink-800 bg-ink-900 shadow-[0_1px_2px_rgb(0_0_0/0.04)] ${className}`}>
      {(title || actions) && (
        <header className="flex items-center justify-between gap-3 px-4 pb-2 pt-3">
          <h2 className="truncate text-sm font-semibold text-ink-100">{title}</h2>
          <div className="flex shrink-0 items-center gap-1.5">{actions}</div>
        </header>
      )}
      <div className={`min-h-0 flex-1 ${bodyClass}`}>{children}</div>
    </section>
  )
}

type Tone = 'plain' | 'primary' | 'danger' | 'quiet'
export function Btn({ children, onClick, disabled, tone = 'plain', title, type = 'button', small }: {
  children: ReactNode; onClick?: () => void; disabled?: boolean; tone?: Tone; title?: string
  type?: 'button' | 'submit'; small?: boolean
}) {
  const tones: Record<Tone, string> = {
    plain: 'border-ink-700 bg-ink-900 text-ink-100 hover:bg-ink-850',
    primary: 'border-transparent bg-accent text-on-accent hover:brightness-105',
    danger: 'border-poly/40 bg-transparent text-poly hover:bg-poly/10',
    quiet: 'border-transparent bg-transparent text-ink-400 hover:bg-ink-850 hover:text-ink-100',
  }
  return (
    <button type={type} title={title} onClick={onClick} disabled={disabled}
      className={`whitespace-nowrap rounded-lg border ${small ? 'px-2 py-0.5 text-[13px]' : 'px-3 py-1.5 text-[13px]'} font-medium
        transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${tones[tone]}`}>
      {children}
    </button>
  )
}

export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label className="block">
      <span className="mb-1 block text-[13px] text-ink-400">{label}</span>
      {children}
      {hint && <span className="mt-0.5 block text-xs text-ink-500">{hint}</span>}
    </label>
  )
}

export const inputCls =
  'w-full rounded-lg border border-ink-700 bg-ink-900 px-2.5 py-1.5 text-[13px] text-ink-100 placeholder:text-ink-500 focus:border-accent/60 focus:outline-none focus:ring-2 focus:ring-accent/15'

const OP_STYLE: Record<string, string> = {
  human: 'text-m0 bg-m0/10',
  cloud_model: 'text-m2 bg-m2/10',
  local_model: 'text-m1 bg-m1/10',
  auto_explore: 'text-ink-300 bg-ink-850',
  replay: 'text-ink-400 bg-ink-850',
}
const OP_LABEL: Record<string, string> = {
  human: '人', cloud_model: '雲端老師', local_model: '本機 AI', auto_explore: '自動探索', replay: '重播',
}
export function OperatorBadge({ op }: { op: Operator | string }) {
  return (
    <span className={`inline-block whitespace-nowrap rounded-full px-2 text-xs leading-5 ${OP_STYLE[op] ?? 'text-ink-300 bg-ink-850'}`}>
      {OP_LABEL[op] ?? op}
    </span>
  )
}

export function StatusDot({ status }: { status: string }) {
  const s = status.toUpperCase()
  const color = s === 'OPTIMAL' || s === 'FEASIBLE' || s === 'SUCCESS' || s === 'DONE' ? 'bg-diff'
    : s === 'OPEN' || s === 'RUNNING' ? 'bg-m1'
    : s === 'QUERY' ? 'bg-ink-500'
    : s === 'UNVERIFIED' ? 'bg-m0' : 'bg-poly'
  return <span className={`inline-block h-1.5 w-1.5 shrink-0 rounded-full ${color}`} />
}

/** The verdict of one step in words. Wires still missing is the first half of the work, not a failure. */
export function StepVerdict({ r }: { r: Pick<StepResult, 'delta' | 'verifier'> }) {
  const d = r.delta ?? {}
  if (d.unrouted) return <span className="text-ink-400">只排了位置，還沒接線</span>
  if (r.verifier?.pass) return <span className="text-diff">{d.verified_gained ? '✓ 通過檢查了' : '✓ 檢查通過'}</span>
  return <span className="text-poly">✗ 沒通過檢查</span>
}

const EP_STATUS: Record<string, string> = {
  open: '進行中', success: '成功', abandoned: '放棄', unverified: '未通過驗證', taken_over: '人接手',
}
export function EpisodeStatus({ status }: { status: string }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-[13px] text-ink-200">
      <StatusDot status={status} />{EP_STATUS[status] ?? status}
    </span>
  )
}

export function Stat({ label, value, sub }: { label: string; value: ReactNode; sub?: ReactNode }) {
  return (
    <div className="min-w-0">
      <div className="text-[13px] text-ink-400">{label}</div>
      <div className="mt-0.5 truncate font-serif text-[22px] font-medium leading-tight text-ink-100">{value}</div>
      {sub && <div className="text-[13px] text-ink-500">{sub}</div>}
    </div>
  )
}

export function Delta({ value, suffix = '' }: { value: unknown; suffix?: string }) {
  if (typeof value !== 'number' || value === 0) return <span className="text-ink-500">±0{suffix}</span>
  const good = value < 0
  return <span className={good ? 'text-diff' : 'text-poly'}>{value > 0 ? '+' : ''}{fmt(value)}{suffix}</span>
}

export function fmt(v: unknown, digits = 2): string {
  if (v === null || v === undefined) return '—'
  if (typeof v === 'number') {
    if (Number.isInteger(v)) return v.toLocaleString()
    return v.toFixed(digits)
  }
  return String(v)
}

export function ago(ts: number): string {
  const s = Date.now() / 1000 - ts
  if (s < 60) return `${Math.round(s)} 秒前`
  if (s < 3600) return `${Math.round(s / 60)} 分前`
  if (s < 86400) return `${Math.round(s / 3600)} 小時前`
  return new Date(ts * 1000).toLocaleDateString()
}

export function ErrorLine({ error }: { error: unknown }) {
  if (!error) return null
  return <p className="rounded-lg bg-poly/10 px-3 py-1.5 text-[13px] text-poly">{(error as Error).message ?? String(error)}</p>
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="flex h-full min-h-24 items-center justify-center p-6 text-center text-[13px] text-ink-500">{children}</div>
}

export function SubTabs<T extends string>({ value, onChange, items }: {
  value: T; onChange: (v: T) => void; items: [T, string][]
}) {
  return (
    <div className="flex flex-wrap gap-1 whitespace-nowrap">
      {items.map(([k, label]) => (
        <button key={k} onClick={() => onChange(k)} aria-pressed={value === k}
          className={`rounded-full px-3 py-1 text-[13px] transition-colors ${value === k
            ? 'bg-ink-850 font-medium text-ink-100 ring-1 ring-ink-800' : 'text-ink-400 hover:bg-ink-850/60 hover:text-ink-200'}`}>
          {label}
        </button>
      ))}
    </div>
  )
}
