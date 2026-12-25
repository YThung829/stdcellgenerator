/** Workspace state and the three things you can do to it. */

import { SANDBOX_ID, type Phase } from './useSandbox'
import type { Sandbox } from './api'

const PHASE_LABEL: Record<Phase, string> = {
  connecting: '沙盒：準備中',
  restoring: '沙盒：正在恢復',
  ready: '沙盒：可以用',
  paused: '沙盒：暫停中',
  failed: '沙盒：打不開',
  offline: '連不上系統',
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
      className="rounded-lg px-3 py-1.5 text-[13px] font-medium text-ink-200
                 ring-1 ring-ink-700 transition hover:bg-ink-850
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
  /** The guided shell already shows the product name above this bar. */
  showBrand?: boolean
}

export function SandboxBar({ sandbox, phase, backend, busy, onPause, onResume,
                             onRebuild, tabs, showSandboxControls = true, showBrand = true }: Props) {
  const live = phase === 'ready'
  return (
    <header className="flex items-center gap-4 whitespace-nowrap border-b border-ink-800
                       bg-ink-950 px-4 py-2">
      {showBrand && (
        <span className="shrink-0 font-serif text-[17px] font-medium text-ink-100">
          <span className="mr-1.5 text-accent">✻</span>CellGenerator Studio
        </span>
      )}
      {!showBrand && <span className="shrink-0 text-[14px] font-medium text-ink-100">開發區 · 沙盒</span>}
      <div className="min-w-0 overflow-x-auto scroll-thin">{tabs}</div>

      {showSandboxControls && (
      <span className={`inline-flex shrink-0 items-center gap-1.5 text-[13px] ${PHASE_STYLE[phase]}`}>
        <span
          className="h-1.5 w-1.5 rounded-full bg-current"
        />
        {PHASE_LABEL[phase]}
      </span>
      )}

      {showSandboxControls &&
        <code className="hidden text-[13px] text-ink-500 xl:inline">{SANDBOX_ID}</code>}
      {backend && (
        <span className="hidden text-[13px] text-ink-500 lg:inline">
          backend <span className="text-ink-400">{backend}</span>
        </span>
      )}
      {showSandboxControls && sandbox?.restored_sessions ? (
        <span className="text-[13px] text-diff">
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
