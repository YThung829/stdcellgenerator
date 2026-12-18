import type { ReactNode } from 'react'
import type { Operator } from './api'

export function Panel({ title, actions, children, className = '', bodyClass = '' }: {
  title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; bodyClass?: string
}) {
  return (
    <section className={`flex min-h-0 flex-col rounded-lg border border-white/[0.07] bg-ink-900 ${className}`}>
      {(title || actions) && (
        <header className="flex items-center justify-between gap-2 border-b border-white/[0.06] px-3 py-2">
          <h2 className="truncate text-[13px] font-semibold text-ink-100">{title}</h2>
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
    plain: 'border-ink-600 bg-ink-800 text-ink-100 hover:bg-ink-700',
    primary: 'border-m1/60 bg-m1/15 text-m1 hover:bg-m1/25',
    danger: 'border-poly/50 bg-poly/10 text-poly hover:bg-poly/20',
    quiet: 'border-transparent bg-transparent text-ink-400 hover:text-ink-100',
  }
  return (
    <button type={type} title={title} onClick={onClick} disabled={disabled}
      className={`whitespace-nowrap rounded border ${small ? 'px-2 py-0.5 text-[11px]' : 'px-2.5 py-1 text-xs'} font-medium
        transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${tones[tone]}`}>
      {children}
    </button>
  )
}

export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label className="block">
      <span className="mb-1 block text-[11px] text-ink-400">{label}</span>
      {children}
      {hint && <span className="mt-0.5 block text-[10.5px] text-ink-500">{hint}</span>}
    </label>
  )
}

export const inputCls =
  'w-full rounded border border-ink-700 bg-ink-950 px-2 py-1 text-xs text-ink-100 placeholder:text-ink-500 focus:border-m1/70 focus:outline-none'

const OP_STYLE: Record<string, string> = {
  human: 'text-m0 border-m0/40',
  cloud_model: 'text-m2 border-m2/40',
  local_model: 'text-m1 border-m1/40',
  auto_explore: 'text-ink-300 border-ink-600',
  replay: 'text-ink-400 border-ink-700',
}
const OP_LABEL: Record<string, string> = {
  human: '人', cloud_model: '雲端老師', local_model: '地端 agent', auto_explore: '自動探索', replay: '重播',
}
export function OperatorBadge({ op }: { op: Operator | string }) {
  return (
    <span className={`inline-block whitespace-nowrap rounded border px-1.5 text-[10.5px] leading-4 ${OP_STYLE[op] ?? 'text-ink-300 border-ink-600'}`}>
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

const EP_STATUS: Record<string, string> = {
  open: '進行中', success: '成功', abandoned: '放棄', unverified: '未通過驗證', taken_over: '人接手',
}
export function EpisodeStatus({ status }: { status: string }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-xs text-ink-200">
      <StatusDot status={status} />{EP_STATUS[status] ?? status}
    </span>
  )
}

export function Stat({ label, value, sub }: { label: string; value: ReactNode; sub?: ReactNode }) {
  return (
    <div className="min-w-0">
      <div className="text-[11px] text-ink-400">{label}</div>
      <div className="truncate text-lg font-semibold leading-tight text-ink-100">{value}</div>
      {sub && <div className="text-[11px] text-ink-500">{sub}</div>}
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
  return <p className="rounded border border-poly/40 bg-poly/10 px-2 py-1 text-xs text-poly">{(error as Error).message ?? String(error)}</p>
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="flex h-full min-h-24 items-center justify-center p-6 text-center text-xs text-ink-500">{children}</div>
}

export function SubTabs<T extends string>({ value, onChange, items }: {
  value: T; onChange: (v: T) => void; items: [T, string][]
}) {
  return (
    <div className="flex gap-4 whitespace-nowrap border-b border-white/[0.06] px-1">
      {items.map(([k, label]) => (
        <button key={k} onClick={() => onChange(k)}
          className={`-mb-px border-b-2 px-1 pb-2 pt-1 text-[13px] transition-colors ${value === k
            ? 'border-m1 text-ink-100' : 'border-transparent text-ink-400 hover:text-ink-200'}`}>
          {label}
        </button>
      ))}
    </div>
  )
}
