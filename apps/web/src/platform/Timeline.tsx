import type { EventRow } from './api'
import { Delta, OperatorBadge, StatusDot, fmt } from './ui'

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
  if (!events.length) return <p className="p-3 text-xs text-ink-500">還沒有任何步驟。</p>
  return (
    <ol className="divide-y divide-ink-800">
      {events.map((e) => {
        const r = e.result
        const solved = r && r.status !== 'QUERY'
        const isSel = selected === e.id
        return (
          <li key={e.id}
            className={`group px-3 py-2 text-xs ${solved ? 'cursor-pointer hover:bg-ink-850' : ''} ${isSel ? 'bg-ink-850 shadow-[inset_2px_0_0_var(--color-m1)]' : ''}`}
            onClick={() => solved && onSelect?.(e)}>
            <div className="flex items-center gap-2">
              <span className="w-5 shrink-0 text-right text-[10.5px] text-ink-500">{e.seq}</span>
              <OperatorBadge op={e.operator} />
              <span className={`truncate font-mono ${e.kind === 'action' ? 'text-ink-100' : 'text-ink-400'}`}>
                {e.action ?? KIND_LABEL[e.kind] ?? e.kind}
              </span>
              {e.kind !== 'action' && e.action && <span className="text-[10.5px] text-ink-500">{KIND_LABEL[e.kind]}</span>}
              {solved && (
                <span className="ml-auto flex shrink-0 items-center gap-1.5">
                  <StatusDot status={r!.status} />
                  <span className="text-ink-200">{fmt(r!.objective)}</span>
                  {'objective' in (r!.delta ?? {}) && <Delta value={r!.delta.objective} />}
                </span>
              )}
            </div>
            {(shortParams(e.params) || e.note) && (
              <div className="mt-0.5 pl-7 text-[11px] text-ink-400">
                {shortParams(e.params) && <span className="font-mono">{shortParams(e.params)}</span>}
                {e.note && <span className="block truncate italic text-ink-500" title={e.note}>{e.note}</span>}
              </div>
            )}
            {solved && r!.verifier && (
              <div className="mt-0.5 flex items-center gap-3 pl-7 text-[10.5px] text-ink-500">
                <span>驗證 {r!.verifier.pass ? <span className="text-diff">通過</span> : <span className="text-poly">未通過</span>}</span>
                {typeof r!.metrics?.via_count === 'number' && <span>via {r!.metrics.via_count as number}</span>}
                {typeof r!.walltime === 'number' && <span>{fmt(r!.walltime, 1)} s</span>}
                {r!.delta?.feasibility_lost && <span className="text-poly">失去可行性</span>}
                {onOverride && e.operator === 'local_model' && e.kind === 'action' && (
                  <button className="ml-auto hidden text-m0 hover:underline group-hover:inline"
                    onClick={(ev) => { ev.stopPropagation(); onOverride(e) }}>推翻這步</button>
                )}
              </div>
            )}
          </li>
        )
      })}
    </ol>
  )
}
