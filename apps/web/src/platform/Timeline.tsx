import type { EventRow } from './api'
import { openRow } from './keys'
import { Delta, OperatorBadge, StatusDot, StepVerdict, fmt } from './ui'

function shortParams(p: Record<string, unknown>): string {
  const entries = Object.entries(p).filter(([, v]) => v !== null && v !== undefined && !(Array.isArray(v) && !v.length))
  if (!entries.length) return ''
  return entries.map(([k, v]) => `${k}=${typeof v === 'object' ? JSON.stringify(v) : String(v)}`).join(' ').slice(0, 90)
}

const KIND_LABEL: Record<string, string> = {
  override: '人推翻', note: '註記', verdict: '結束', rejected: '前置條件不符', query: '查詢',
}

/** Every step of an episode, newest last: who did what, and what it changed. */
export function Timeline({ events, selected, onSelect, onOverride }: {
  events: EventRow[]; selected?: number | null
  onSelect?: (e: EventRow) => void; onOverride?: (e: EventRow) => void
}) {
  if (!events.length) return <p className="p-3 text-[13px] text-ink-500">還沒有任何步驟。</p>
  return (
    <ol className="divide-y divide-ink-800">
      {events.map((e) => {
        const r = e.result
        const solved = r && r.status !== 'QUERY'
        const isSel = selected === e.id
        return (
          <li key={e.id}
            className={`group px-3 py-2 text-[13px] ${solved && onSelect ? 'cursor-pointer hover:bg-ink-850' : ''} ${isSel ? 'bg-ink-850 shadow-[inset_2px_0_0_var(--color-accent)]' : ''}`}
            {...(solved && onSelect ? openRow(() => onSelect(e)) : {})}>
            <div className="flex items-center gap-2">
              <span className="w-5 shrink-0 text-right text-xs text-ink-500">{e.seq}</span>
              <OperatorBadge op={e.operator} />
              <span className={`truncate font-mono ${e.kind === 'action' ? 'text-ink-100' : 'text-ink-400'}`}>
                {e.action ?? KIND_LABEL[e.kind] ?? e.kind}
              </span>
              {e.kind !== 'action' && e.action && <span className="text-xs text-ink-500">{KIND_LABEL[e.kind]}</span>}
              {solved && (
                <span className="ml-auto flex shrink-0 items-center gap-1.5">
                  <StatusDot status={r!.status} />
                  <span className="text-ink-200">{fmt(r!.objective)}</span>
                  {typeof r!.delta?.objective === 'number' && !r!.delta.unrouted && <Delta value={r!.delta.objective} />}
                </span>
              )}
            </div>
            {(shortParams(e.params) || e.note) && (
              <div className="mt-0.5 pl-7 text-xs text-ink-400">
                {shortParams(e.params) && <span className="font-mono">{shortParams(e.params)}</span>}
                {e.note && <span className="block truncate text-ink-500" title={e.note}>{e.note}</span>}
              </div>
            )}
            {solved && r!.verifier && (
              <div className="mt-0.5 flex items-center gap-3 pl-7 text-xs text-ink-500">
                <StepVerdict r={r!} />
                {typeof r!.metrics?.via_count === 'number' && <span>via {r!.metrics.via_count as number}</span>}
                {typeof r!.walltime === 'number' && <span>{fmt(r!.walltime, 1)} s</span>}
                {r!.delta?.feasibility_lost && <span className="text-poly">失去可行性</span>}
              </div>
            )}
            {onOverride && e.operator === 'local_model' && e.kind === 'action' && e.action !== 'finish' && (
              <div className="mt-1 pl-7">
                <button className="rounded-md px-1.5 py-0.5 text-xs text-accent ring-1 ring-accent/30 hover:bg-accent/10"
                  onClick={(ev) => { ev.stopPropagation(); onOverride(e) }}>推翻這步</button>
              </div>
            )}
          </li>
        )
      })}
    </ol>
  )
}
