/** Workspace state and the three things you can do to it. */

import { SANDBOX_ID, type Phase } from './useSandbox'
import type { Sandbox } from './api'

const PHASE_LABEL: Record<Phase, string> = {
  connecting: 'connecting',
  restoring: 'restoring',
  ready: 'running',
  paused: 'paused',
  failed: 'failed',
  offline: 'API offline',
}

const PHASE_STYLE: Record<Phase, string> = {
  connecting: 'text-m0',
  restoring: 'text-m0',
  ready: 'text-diff',
  paused: 'text-ink-300',
  failed: 'text-poly',
  offline: 'text-poly',
}

function Button({ children, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      {...props}
      className="rounded px-2.5 py-1 text-xs font-medium text-ink-200
                 ring-1 ring-white/10 transition hover:bg-white/[0.06]
                 hover:text-ink-100 disabled:cursor-not-allowed
                 disabled:opacity-35 disabled:hover:bg-transparent"
    >
      {children}
    </button>
  )
}

interface Props {
  sandbox?: Sandbox
  phase: Phase
  backend?: string
  busy: boolean
  onPause: () => void
  onResume: () => void
  onRebuild: () => void
  tabs?: React.ReactNode
  /** The workspace state and its controls only mean anything in Tab 1. */
  showSandboxControls?: boolean
}

export function SandboxBar({ sandbox, phase, backend, busy, onPause, onResume,
                             onRebuild, tabs, showSandboxControls = true }: Props) {
  const live = phase === 'ready'
  return (
    <header className="flex items-center gap-3 whitespace-nowrap border-b border-white/[0.06]
                       bg-ink-900 px-4 py-2">
      <span className="shrink-0 text-sm font-semibold text-ink-100">CellGenerator Studio</span>
      <div className="min-w-0 overflow-x-auto scroll-thin">{tabs}</div>

      {showSandboxControls && (
      <span className={`inline-flex shrink-0 items-center gap-1.5 text-xs ${PHASE_STYLE[phase]}`}>
        <span
          className={`h-1.5 w-1.5 rounded-full bg-current
                      ${phase === 'restoring' || phase === 'connecting' ? 'animate-pulse' : ''}`}
        />
        {PHASE_LABEL[phase]}
      </span>
      )}

      {showSandboxControls &&
        <code className="hidden text-xs text-ink-500 xl:inline">{SANDBOX_ID}</code>}
      {backend && (
        <span className="hidden text-xs text-ink-500 lg:inline">
          backend <span className="text-ink-400">{backend}</span>
        </span>
      )}
      {showSandboxControls && sandbox?.restored_sessions ? (
        <span className="text-xs text-emerald-500/80">
          已還原 {sandbox.restored_sessions} 段對話
        </span>
      ) : null}

      {showSandboxControls && (
        <div className="ml-auto flex shrink-0 items-center gap-2">
          {/* Pausing snapshots first, so it is safe to leave; resume re-derives
              the sandbox address, which changes across the cycle. */}
          <Button onClick={onPause} disabled={!live || busy}>暫停</Button>
          <Button onClick={onResume} disabled={live || busy}>恢復</Button>
          <Button onClick={onRebuild} disabled={busy}>重建</Button>
        </div>
      )}
    </header>
  )
}
