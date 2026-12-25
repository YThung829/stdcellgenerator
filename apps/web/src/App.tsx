import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import { Experiments } from './experiments/Experiments'
import { Shell } from './guide/Shell'
import { StoreProvider } from './guide/store'
import type { Advanced } from './guide/route'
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
import { DevBacklog, WeightsPanel } from './guide/AdvancedExtras'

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

const openEpisode = (id: string | null) => { window.location.hash = `/workbench${id ? `/${id}` : ''}` }

/** The readable sentence of an API error, not its JSON. */
function readableError(message: string): string {
  try {
    const detail = JSON.parse(message)?.detail
    if (typeof detail === 'string') return detail
  } catch { /* not JSON */ }
  return message
}

/** Say what to do next, in the reader's language; keep the raw text for whoever has to fix it. */
function plainSandboxError(message: string): ReactNode {
  const raw = readableError(message)
  if (!/opencode/i.test(raw) || !/not found|找不到/i.test(raw)) return raw
  return <>這台電腦還沒有安裝 opencode，所以沙盒打不開。請在終端機輸入 <code className="font-mono font-bold">npm i -g opencode-ai</code>，裝好後按「重建」。旁邊的「積木代數」和「待辦」現在就能用。</>
}

/**
 * The development zone owns the sandbox. It only boots one when somebody
 * actually opens the zone, and stays mounted afterwards so switching pages
 * does not reload the opencode session.
 */
function DevelopArea() {
  const { sandbox, phase, backend, error, actions } = useSandbox()
  const busy = actions.ensure.isPending || actions.resume.isPending || actions.pause.isPending || actions.rebuild.isPending
  const [sub, setSub] = useState<'sandbox' | 'algebra' | 'backlog'>('sandbox')
  return (
    <div className="flex min-h-0 flex-1 flex-col bg-ink-950 text-ink-200">
      <div className="studio shrink-0"><SandboxBar sandbox={sandbox} phase={error && !sandbox?.proxy_url && phase !== 'offline' ? 'failed' : phase} backend={backend} busy={busy} showBrand={false}
        onPause={() => actions.pause.mutate()} onResume={() => actions.resume.mutate()} onRebuild={() => actions.rebuild.mutate()} /></div>
      {error && phase !== 'offline' && (
        <p className="studio mx-4 mt-2 rounded-lg bg-poly/10 px-3 py-2 text-[13px] text-poly">{plainSandboxError(error.message)}</p>
      )}
      <div className="studio px-4 py-2.5">
        <SubTabs value={sub} onChange={setSub} items={[
          ['sandbox', '沙盒（和 agent 討論、寫 Python 積木）'], ['algebra', '積木代數（組合、驗證、證明）'], ['backlog', '待辦（系統發現的知識缺口）'],
        ]} />
      </div>
      <div className={`min-h-0 flex-1 ${sub === 'sandbox' ? 'flex' : 'hidden'}`}>
        <main className="studio min-w-0 flex-1">
          {/* Not both "preparing" and an error: the red line above already says what to do. */}
          {error && phase !== 'offline' && !sandbox?.proxy_url
            ? <p className="p-6 text-sm text-ink-300">沙盒還沒開。照上面紅色那一行做就可以。</p>
            : <OpencodeFrame url={sandbox?.proxy_url} phase={phase} />}
        </main>
        <div className="studio flex min-h-0 shrink-0"><Sidebar ready={phase === 'ready'} lastSmoke={sandbox?.last_smoke} /></div>
      </div>
      {sub === 'algebra' && <div className="studio min-h-0 flex-1 text-ink-200"><AlgebraLab /></div>}
      {sub === 'backlog' && <div className="guide scroll-thin min-h-0 flex-1 overflow-auto"><DevBacklog /></div>}
    </div>
  )
}

function ExperimentZone() {
  const [sub, setSub] = useState<'batch' | 'sweep' | 'netlist'>('batch')
  return (
    <div className="flex min-h-0 flex-1 flex-col bg-ink-950">
      <div className="px-4 py-2.5">
        <SubTabs value={sub} onChange={setSub} items={[
          ['batch', '一次跑很多顆 cell'], ['sweep', '繞線參數掃描（固定 placement）'], ['netlist', 'Netlist → Layout'],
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

function AdvancedArea({ page, ep, visible }: { page: Advanced; ep: string | null; visible: boolean }) {
  const [devMounted, setDevMounted] = useState(false)
  useEffect(() => { if (visible && page === 'develop') setDevMounted(true) }, [visible, page])
  const showDev = visible && page === 'develop'
  return (
    <>
      {devMounted && <div className={showDev ? 'flex min-h-0 flex-1 flex-col' : 'hidden'}><DevelopArea /></div>}
      {visible && page !== 'develop' && (
        <main id="main" className="flex min-h-0 flex-1 flex-col bg-ink-950 text-ink-200">
          {page === 'experiment' && <div className="studio flex min-h-0 flex-1 flex-col"><ExperimentZone /></div>}
          {page === 'workbench' && <div className="studio min-h-0 flex-1"><Workbench episodeId={ep} onOpen={openEpisode} /></div>}
          {page === 'episodes' && <div className="studio min-h-0 flex-1"><Episodes onOpen={(id) => openEpisode(id)} /></div>}
          {page === 'knowledge' && <div className="studio min-h-0 flex-1"><Knowledge /></div>}
          {page === 'training' && (
            // One scroll area only: the fine-tune band stays on top, the old page scrolls below it.
            <div className="flex min-h-0 flex-1 flex-col">
              <div className="guide shrink-0"><WeightsPanel /></div>
              <div className="studio min-h-0 flex-1"><Training /></div>
            </div>
          )}
        </main>
      )}
    </>
  )
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <StoreProvider>
        <Shell renderAdvanced={(page, ep, visible) => <AdvancedArea page={page} ep={ep} visible={visible} />} />
      </StoreProvider>
    </QueryClientProvider>
  )
}
