import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import { Experiments } from './experiments/Experiments'
import { OpencodeFrame } from './OpencodeFrame'
import { Episodes } from './platform/Episodes'
import { Knowledge } from './platform/Knowledge'
import { NetlistToLayout, RoutingSweep } from './platform/Lab'
import { Training } from './platform/Training'
import { SubTabs } from './platform/ui'
import { AlgebraLab } from './platform/AlgebraLab'
import { Workbench } from './platform/Workbench'
import { SandboxBar } from './SandboxBar'
import { Sidebar } from './Sidebar'
import { useSandbox } from './useSandbox'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // Sandbox state changes underneath us (a solve finishes, the agent
      // writes a file), so polled data is never treated as fresh.
      staleTime: 0,
      retry: 1,
      refetchOnWindowFocus: true,
    },
  },
})

type Tab = 'develop' | 'experiment' | 'workbench' | 'episodes' | 'knowledge' | 'training'

const TABS: [Tab, string][] = [
  ['develop', '開發區'],
  ['experiment', '實驗區'],
  ['workbench', 'Agent 工作台'],
  ['episodes', 'Episodes'],
  ['knowledge', '知識庫'],
  ['training', '訓練與評估'],
]

function Tabs({ tab, onChange }: { tab: Tab; onChange: (t: Tab) => void }) {
  return (
    <nav className="flex items-center gap-1">
      {TABS.map(([key, label], i) => (
        <span key={key} className="flex items-center">
          {/* The first two are the studio; the rest are the platform's. */}
          {i === 2 && <span className="mx-2 h-4 w-px bg-white/10" />}
          <button
            onClick={() => onChange(key)}
            className={`whitespace-nowrap rounded px-2.5 py-1 text-xs font-medium transition ${
              tab === key ? 'bg-white/[0.08] text-ink-100' : 'text-ink-400 hover:text-ink-200'
            }`}
          >
            {label}
          </button>
        </span>
      ))}
    </nav>
  )
}

/** `#/workbench/ep_x` survives a reload; the tab and episode live in the hash. */
function useHashRoute(): [Tab, string | null, (t: Tab, ep?: string | null) => void] {
  const parse = () => {
    const [, t, ep] = window.location.hash.split('/')
    const tab = (TABS.find(([k]) => k === t)?.[0] ?? 'develop') as Tab
    return { tab, ep: ep || null }
  }
  const [route, setRoute] = useState(parse)
  useEffect(() => {
    const on = () => setRoute(parse())
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])
  const go = (t: Tab, ep?: string | null) => {
    const e = ep === undefined ? (t === 'workbench' ? route.ep : null) : ep
    window.location.hash = `/${t}${e ? `/${e}` : ''}`
  }
  return [route.tab, route.ep, go]
}

function DevelopZone({ sandbox }: { sandbox: ReactNode }) {
  // Kept mounted: switching sub-tabs must not reload the opencode session.
  const [sub, setSub] = useState<'sandbox' | 'algebra'>('sandbox')
  return (
    <div className="flex min-h-0 flex-1 flex-col bg-ink-950">
      <div className="px-4 pt-2">
        <SubTabs value={sub} onChange={setSub} items={[
          ['sandbox', '沙盒（和 agent 討論、寫 Python 積木）'], ['algebra', '積木代數（組合、驗證、證明）'],
        ]} />
      </div>
      <div className={`min-h-0 flex-1 ${sub === 'sandbox' ? 'flex' : 'hidden'}`}>{sandbox}</div>
      {sub === 'algebra' && <div className="min-h-0 flex-1 text-ink-200"><AlgebraLab /></div>}
    </div>
  )
}

function ExperimentZone({ openEpisode }: { openEpisode: (id: string) => void }) {
  const [sub, setSub] = useState<'batch' | 'sweep' | 'netlist'>('batch')
  return (
    <div className="flex min-h-0 flex-1 flex-col bg-ink-950">
      <div className="px-4 pt-2">
        <SubTabs value={sub} onChange={setSub} items={[
          ['batch', '批次實驗（artifact × cells）'], ['sweep', '繞線參數掃描（固定 placement）'], ['netlist', 'Netlist → Layout'],
        ]} />
      </div>
      <div className="min-h-0 flex-1">
        {sub === 'batch' && <div className="flex h-full bg-slate-950"><Experiments /></div>}
        {sub === 'sweep' && <RoutingSweep onOpen={openEpisode} />}
        {sub === 'netlist' && <NetlistToLayout onOpen={openEpisode} />}
      </div>
    </div>
  )
}

/** The API answers `{"detail": "..."}`; show the sentence, not the JSON. */
function readableError(message: string): string {
  try {
    const detail = JSON.parse(message)?.detail
    if (typeof detail === 'string') return detail
  } catch { /* not JSON */ }
  return message
}

function Studio() {
  const [tab, episodeId, go] = useHashRoute()
  const { sandbox, phase, backend, error, actions } = useSandbox()
  const busy = actions.ensure.isPending || actions.resume.isPending
    || actions.pause.isPending || actions.rebuild.isPending
  const openEpisode = (id: string | null) => go('workbench', id)

  return (
    <div className="flex h-full flex-col bg-ink-950 text-ink-200">
      <SandboxBar
        sandbox={sandbox}
        phase={phase}
        backend={backend}
        busy={busy}
        onPause={() => actions.pause.mutate()}
        onResume={() => actions.resume.mutate()}
        onRebuild={() => actions.rebuild.mutate()}
        tabs={<Tabs tab={tab} onChange={(t) => go(t)} />}
        // The sandbox controls belong to the development area; showing them
        // beside an experiment would invite pausing the workspace by mistake.
        showSandboxControls={tab === 'develop'}
      />

      {error && phase !== 'offline' && tab === 'develop' && (
        <p className="border-b border-rose-900/60 bg-rose-950/40 px-4 py-1.5
                      text-xs text-rose-200">
          {readableError(error.message)}
        </p>
      )}

      {tab === 'develop' && (
        <DevelopZone
          sandbox={
            <div className="flex min-h-0 flex-1">
              <main className="min-w-0 flex-1">
                <OpencodeFrame url={sandbox?.proxy_url} phase={phase} />
              </main>
              <Sidebar ready={phase === 'ready'} lastSmoke={sandbox?.last_smoke} />
            </div>
          }
        />
      )}
      {tab === 'experiment' && <ExperimentZone openEpisode={(id) => openEpisode(id)} />}
      {tab !== 'develop' && tab !== 'experiment' && (
        <div className="min-h-0 flex-1 bg-ink-950 text-ink-200">
          {tab === 'workbench' && <Workbench episodeId={episodeId} onOpen={openEpisode} />}
          {tab === 'episodes' && <Episodes onOpen={(id) => openEpisode(id)} />}
          {tab === 'knowledge' && <Knowledge />}
          {tab === 'training' && <Training />}
        </div>
      )}
    </div>
  )
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <Studio />
    </QueryClientProvider>
  )
}
