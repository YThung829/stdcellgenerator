/** Top bar, reading settings, and the page switch for the whole app. */
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Agents } from './Agents'
import { Boundary } from './Boundary'
import { useSoft } from './gapi'
import { Icon, type IconName } from './icons'
import { Btn, NotReady } from './kit'
import { ADVANCED_PAGES, STATIONS, href, stationHref, useRoute, type Advanced, type Route } from './route'
import { AdvancedCards, Start } from './Start'
import { Status } from './Status'
import { useStore, type Settings } from './journey'
import { S1Circuit } from './stations/S1Circuit'
import { S2Process } from './stations/S2Process'
import { S3Run } from './stations/S3Run'
import { S4Result } from './stations/S4Result'
import { S5Files } from './stations/S5Files'
import { S6Teach } from './stations/S6Teach'

const STATION_PAGES = [S1Circuit, S2Process, S3Run, S4Result, S5Files, S6Teach]
const isAdvanced = (r: Route): r is { page: Advanced; ep: string | null } =>
  ['develop', 'experiment', 'workbench', 'episodes', 'knowledge', 'training'].includes(r.page)

function NavLink({ to, icon, children, active }: { to: string; icon: IconName; children: ReactNode; active: boolean }) {
  return (
    <a href={to} aria-current={active ? 'page' : undefined}
      className={`inline-flex min-h-[48px] items-center gap-2 rounded-xl px-3.5 t-body font-bold no-underline
        ${active ? 'bg-brand-tint text-brand-dark shadow-[inset_0_-3px_0_var(--color-brand)]' : 'text-text hover:bg-line-soft'}`}>
      <Icon name={icon} size={22} />{children}
    </a>
  )
}

function Choice<T extends string>({ label, value, options, onChange }: {
  label: string; value: T; options: [T, string][]; onChange: (v: T) => void
}) {
  return (
    <fieldset className="g-stack !gap-2">
      <legend className="t-body font-bold">{label}</legend>
      <div className="flex flex-wrap gap-2">
        {options.map(([v, t]) => (
          <Btn key={v} size="sm" tone={value === v ? 'primary' : 'secondary'} pressed={value === v} onClick={() => onChange(v)}
            icon={value === v ? 'check' : undefined}>{t}</Btn>
        ))}
      </div>
    </fieldset>
  )
}

function SettingsMenu() {
  const { settings, setSettings } = useStore()
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    // Move focus into the panel; Escape closes it and gives focus back to the button.
    ref.current?.querySelector<HTMLButtonElement>('#reading-settings button')?.focus()
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { setOpen(false); ref.current?.querySelector<HTMLButtonElement>('button')?.focus() }
    }
    const onDown = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('keydown', onKey)
    document.addEventListener('mousedown', onDown)
    return () => { document.removeEventListener('keydown', onKey); document.removeEventListener('mousedown', onDown) }
  }, [open])
  return (
    <div ref={ref} className="relative">
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-controls="reading-settings"
        className="inline-flex min-h-[48px] items-center gap-2 rounded-xl border-2 border-line bg-card px-3.5 t-body font-bold text-text hover:border-soft">
        <Icon name="text" size={22} />閱讀設定
      </button>
      {open && (
        <div id="reading-settings" role="dialog" aria-label="閱讀設定"
          className="absolute right-0 top-full z-50 mt-2 max-h-[80vh] w-[min(28rem,90vw)] overflow-y-auto rounded-3xl border-2 border-line bg-card p-6 shadow-2xl">
          <div className="g-stack">
            <Choice<Settings['text']> label="字的大小" value={settings.text} onChange={(v) => setSettings({ text: v })}
              options={[['m', '標準'], ['l', '大'], ['xl', '特大']]} />
            <Choice<Settings['spacing']> label="行和字的間距" value={settings.spacing} onChange={(v) => setSettings({ spacing: v })}
              options={[['normal', '標準'], ['wide', '加寬']]} />
            <Choice<Settings['motion']> label="動畫" value={settings.motion} onChange={(v) => setSettings({ motion: v })}
              options={[['on', '開'], ['off', '關']]} />
            <p className="t-small text-soft">設定會記在這台電腦上。</p>
            <Btn icon="check" onClick={() => setOpen(false)}>好了</Btn>
          </div>
        </div>
      )}
    </div>
  )
}

function TopBar({ route }: { route: Route }) {
  const [menu, setMenu] = useState(false)
  useEffect(() => { setMenu(false) }, [route])
  const inStations = route.page === 'start' || route.page === 'station'
  const inAdvanced = route.page === 'advanced' || isAdvanced(route)
  return (
    <header className="guide z-30 border-b-2 border-line bg-card">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-3 focus:top-3 focus:z-50 focus:rounded-xl focus:bg-brand focus:px-4 focus:py-2 focus:text-white">
        跳到主要內容
      </a>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-2 px-3 py-1.5 sm:px-5 lg:gap-x-4 lg:py-2.5">
        <a href={href({ page: 'start' })} aria-label="排版工作站，回到起點" className="mr-auto flex min-h-[48px] items-center gap-2.5 rounded-xl no-underline lg:mr-2">
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-brand text-white"><Icon name="chip" size={24} /></span>
          <span className="hidden t-lead font-bold text-text sm:inline">排版工作站</span>
        </a>
        <div className="lg:hidden">
          <Btn icon={menu ? 'x' : 'list'} onClick={() => setMenu((m) => !m)} expanded={menu} controls="main-nav">選單</Btn>
        </div>
        <nav id="main-nav" aria-label="主選單" className={`${menu ? 'order-last flex w-full flex-col items-stretch' : 'hidden'} gap-1 lg:order-none lg:flex lg:w-auto lg:flex-row lg:items-center`}>
          <NavLink to={href({ page: 'start' })} icon="home" active={inStations}>從這裡開始</NavLink>
          <NavLink to={href({ page: 'advanced' })} icon="grid" active={inAdvanced}>進階工具</NavLink>
          <NavLink to={href({ page: 'status' })} icon="pulse" active={route.page === 'status'}>系統狀態</NavLink>
          <NavLink to={href({ page: 'agents' })} icon="plug" active={route.page === 'agents'}>給 Agent 用</NavLink>
        </nav>
        <div className="lg:ml-auto"><SettingsMenu /></div>
      </div>
    </header>
  )
}

/** Advanced pages keep their original dense layout; this bar says where you are and how to get back. */
/** Pages whose lists would only look empty when the system is off. The others say it themselves. */
const SILENT_WHEN_OFF: Advanced[] = ['knowledge', 'experiment', 'workbench', 'episodes']

function AdvancedBar({ page }: { page: Advanced }) {
  const { journey } = useStore()
  const alive = useSoft<unknown>(['alive'], SILENT_WHEN_OFF.includes(page) ? '/meta' : null, 15000)
  const items = ADVANCED_PAGES.filter((a) => a.key !== 'status' && a.key !== 'agents')
  // Came here from station 3 (我自己來): show the way back, in the place every page has its next step.
  const fromStation3 = page === 'workbench' && journey.mode === 'manual' && !!journey.episodeId && !journey.runFinished
  return (
    <div className="guide border-b-2 border-line bg-paper px-5 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <Btn size="sm" icon="left" href={href({ page: 'advanced' })}>進階工具</Btn>
        <span aria-hidden className="mx-1 text-soft">›</span>
        <nav aria-label="進階頁面" className="flex flex-wrap gap-1">
          {items.map((a) => (
            <a key={a.key} href={href({ page: a.key as Advanced, ep: null })} aria-current={a.key === page ? 'page' : undefined}
              className={`inline-flex min-h-[44px] items-center gap-2 rounded-xl px-3 t-small font-bold no-underline
                ${a.key === page ? 'bg-card text-text ring-2 ring-line' : 'text-soft hover:bg-line-soft hover:text-text'}`}>
              <Icon name={a.icon} size={20} />{a.name}
            </a>
          ))}
        </nav>
      </div>
      {alive.data?.state === 'offline' && (
        <div className="mt-2 max-w-3xl"><NotReady what="系統" state="offline" onRetry={() => location.reload()} /></div>
      )}
      {fromStation3 && (
        <div className="mt-2 flex flex-wrap items-center gap-3 rounded-2xl border-2 border-info/40 bg-info-tint px-4 py-2">
          <Icon name="flag" size={24} className="text-info" />
          <p className="flex-1 basis-64 !max-w-none t-body">在右邊按<b>「執行並求解」</b>。有結果後，回到第 3 站。</p>
          <Btn tone="primary" icon="left" href={stationHref(3)}>回到第 3 站</Btn>
        </div>
      )}
    </div>
  )
}

function AdvancedIndex() {
  return (
    <div className="mx-auto w-full max-w-[1200px] px-6 pb-16 pt-8 lg:px-10">
      <h1 className="t-h1 font-bold">進階工具</h1>
      <p className="mt-2 t-lead">給熟悉系統的人。這些頁面的資訊比較多。</p>
      <div className="mt-6"><AdvancedCards /></div>
      <div className="mt-8"><Btn icon="home" href={href({ page: 'start' })}>回到起點</Btn></div>
    </div>
  )
}

function pageName(r: Route): string {
  if (r.page === 'station') return `第 ${r.n} 站：${STATIONS[r.n - 1].name}`
  if (r.page === 'start') return '從這裡開始'
  if (r.page === 'advanced') return '進階工具'
  return ADVANCED_PAGES.find((a) => a.key === r.page)?.name ?? '排版工作站'
}

export function Shell({ renderAdvanced }: { renderAdvanced: (page: Advanced, ep: string | null, visible: boolean) => ReactNode }) {
  const route = useRoute()
  const mainRef = useRef<HTMLElement>(null)
  const adv = isAdvanced(route)
  const key = route.page === 'station' ? `s${route.n}` : route.page

  useEffect(() => { document.title = `${pageName(route)}｜排版工作站` }, [route])

  // A file dropped beside the drop box must not make the browser leave the app and open the file.
  useEffect(() => {
    const keep = (e: DragEvent) => { if (e.dataTransfer?.types.includes('Files')) e.preventDefault() }
    window.addEventListener('dragover', keep)
    window.addEventListener('drop', keep)
    return () => { window.removeEventListener('dragover', keep); window.removeEventListener('drop', keep) }
  }, [])

  // A new page starts at the top, and focus moves to it for keyboard and screen-reader users.
  const firstRender = useRef(true)
  useEffect(() => {
    if (adv) return
    const main = mainRef.current
    if (!main) return
    main.scrollTop = 0
    if (firstRender.current) { firstRender.current = false; return }
    const h1 = main.querySelector('h1')
    if (h1) {
      h1.setAttribute('tabindex', '-1')
      ;(h1 as HTMLElement).focus({ preventScroll: true })
      main.scrollTop = 0
    }
  }, [key, adv])

  const Station = route.page === 'station' ? STATION_PAGES[route.n - 1] : null
  return (
    <div className="flex h-full flex-col bg-paper">
      <TopBar route={route} />
      {adv && <AdvancedBar page={route.page as Advanced} />}
      {/* Advanced pages are rendered by the old studio code (kept mounted where it matters). */}
      <Boundary page={key}>{renderAdvanced(adv ? (route.page as Advanced) : 'knowledge', adv ? route.ep : null, adv)}</Boundary>
      {!adv && (
        <main id="main" ref={mainRef} className="guide scroll-thin relative min-h-0 flex-1 overflow-y-auto">
          <Boundary page={key}>{Station ? <Station key={key} />
            : route.page === 'status' ? <Status />
            : route.page === 'agents' ? <Agents />
            : route.page === 'advanced' ? <AdvancedIndex />
            : <Start />}</Boundary>
        </main>
      )}
    </div>
  )
}
