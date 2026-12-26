/**
 * The one layout every station uses, so nothing moves between stations:
 * stepper → title → three boxes (要做什麼／要看什麼／東西在哪) → the work →
 * a bottom bar with 完成！ and 上一站／下一站 always in the same place.
 */
import { useEffect, useRef, type ReactNode } from 'react'
import { Icon, type IconName } from './icons'
import { Btn, Notice, SpeakBtn } from './kit'
import { STATIONS, go, href, stationHref } from './route'
import { stationDone, useStore } from './journey'
import { pointAt } from './format'

export function Stepper({ current }: { current: number }) {
  const { journey } = useStore()
  return (
    <nav aria-label="六個站">
      <ol className="flex items-start">
        {STATIONS.map((s, i) => {
          const done = stationDone(journey, s.n)
          const here = s.n === current
          return (
            <li key={s.n} className="flex min-w-0 flex-1 items-start">
              <a href={stationHref(s.n)} aria-current={here ? 'step' : undefined}
                aria-label={`第 ${s.n} 站：${s.name}${here ? '，你在這裡' : done ? '，完成' : ''}`}
                className="group flex min-w-0 flex-1 flex-col items-center gap-1.5 rounded-xl px-1 py-1 text-center no-underline">
                <span className={`flex h-9 w-9 items-center sm:h-12 sm:w-12 justify-center rounded-full border-[3px] t-lead font-bold
                  ${here ? 'border-brand bg-brand text-white' : done ? 'border-ok bg-ok-tint text-ok' : 'border-line bg-card text-soft group-hover:border-soft'}`}>
                  {done && !here ? <Icon name="check" size={26} /> : s.n}
                </span>
                <span className={`hidden t-small leading-tight sm:block ${here ? 'font-bold text-text' : 'text-soft'}`}>{s.name}</span>
                <span className="hidden t-small leading-tight text-soft sm:block">
                  {here ? <span className="font-bold text-brand-dark">你在這裡</span> : done ? <span className="text-ok">完成</span> : ' '}
                </span>
              </a>
              {i < STATIONS.length - 1 && <span aria-hidden className={`mt-7 hidden h-[3px] w-6 shrink-0 rounded sm:block lg:w-10 ${stationDone(journey, s.n) ? 'bg-ok/60' : 'bg-line'}`} />}
            </li>
          )
        })}
      </ol>
    </nav>
  )
}

function Box({ icon, title, tint, children, action }: { icon: IconName; title: string; tint: string; children: ReactNode; action?: ReactNode }) {
  return (
    <section className={`station-box flex flex-col gap-2 rounded-3xl border-2 px-5 py-4 ${tint}`}>
      <h2 className="flex items-center gap-2.5 t-body font-bold">
        <span className="rounded-full bg-card p-1.5 shadow-sm"><Icon name={icon} size={22} /></span>{title}
      </h2>
      <div className="g-stack !gap-2">{children}</div>
      {action}
    </section>
  )
}

/** Stations 1 and 2, when a run already finished: changing the choice means solving again. */
export function ChangeWarning() {
  const { journey } = useStore()
  if (!stationDone(journey, 3)) return null
  return (
    <Notice tone="info" title="已經排過一次了。">
      <p>換了以後，要再排一次。舊的結果還在「工作紀錄」。</p>
    </Notice>
  )
}

export function StationFrame({ n, todo, look, where, whereExtra, lookTarget, needs = [], doneText, hint, action, speak = '', children }: {
  n: number; todo: string; look: string; where: string; whereExtra?: ReactNode; lookTarget?: string
  needs?: number[]; doneText?: ReactNode; children: ReactNode
  /** The one thing to press here. It lives in the bottom bar, so it is always on screen; `hint` says so in words. */
  action?: ReactNode; hint?: string
  /** Read out after the three boxes: what this page found. */
  speak?: string
}) {
  const { journey, update, reset } = useStore()
  const meta = STATIONS[n - 1]
  const done = stationDone(journey, n)
  const missing = needs.find((m) => !stationDone(journey, m))
  const prev = n > 1 ? STATIONS[n - 2] : null
  const next = n < 6 ? STATIONS[n] : null
  const say = `第${n}站，${meta.name}。要做什麼：${todo} 要看什麼：${look} 東西在哪：${where} ${speak}`
  const nextBlocked = journey.tour && !done

  // The pressed button leaves the bar when the station is done: hand its focus to 下一站.
  const wasDone = useRef(done)
  useEffect(() => {
    if (done && !wasDone.current && (document.activeElement === document.body || !document.activeElement)) {
      document.getElementById('next-station')?.focus({ preventScroll: true })
    }
    wasDone.current = done
  }, [done])

  return (
    <div className="flex min-h-full flex-col">
      <div className="mx-auto w-full max-w-[1200px] flex-1 px-4 pb-12 pt-4 sm:px-6 lg:px-10">
        {journey.tour && (
          <div className="mb-5 flex flex-wrap items-center gap-4 rounded-2xl border-2 border-info/40 bg-info-tint px-5 py-3">
            <Icon name="map" className="text-info" />
            <p className="flex-1 basis-64 !max-w-none t-body"><b>跟著做模式：</b>照著粉紅色框框做就好。</p>
            <Btn size="sm" tone="quiet" icon="x" onClick={() => update({ tour: false })}>離開跟著做</Btn>
          </div>
        )}
        <Stepper current={n} />

        <header className="station-top mt-4 flex flex-wrap items-end justify-between gap-4">
          <h1 className="t-h1 font-bold text-text">第 {n} 站：{meta.name}<span className="ml-3 inline-block whitespace-nowrap t-body font-bold text-brand-dark">共 6 站</span></h1>
          <SpeakBtn text={say} />
        </header>

        <div className="station-top mt-4 grid gap-4 lg:grid-cols-3">
          <Box icon="hand" title="要做什麼" tint="border-brand/30 bg-brand-tint">
            <p className="t-lead font-bold">{todo}</p>
          </Box>
          <Box icon="eye" title="要看什麼" tint="border-info/30 bg-info-tint"
            action={lookTarget && !missing ? <Btn size="sm" icon="pointer" onClick={() => pointAt(lookTarget)} className="self-start">指給我看</Btn> : undefined}>
            <p className="t-body">{look}</p>
          </Box>
          <Box icon="folder" title="東西在哪" tint="border-ok/30 bg-ok-tint">
            <p className="t-body">{where}</p>
            {whereExtra}
          </Box>
        </div>

        <div className="mt-6 g-stack">
          {missing ? (
            <Notice tone="warn" title={`請先完成第 ${missing} 站：${STATIONS[missing - 1].name}`}
              action={<Btn tone="primary" icon="left" href={stationHref(missing)}>去第 {missing} 站</Btn>}>
              <p>這一站要用到第 {missing} 站的結果。</p>
            </Notice>
          ) : children}
        </div>
      </div>

      {/* Bottom bar: same place on every station. */}
      <nav aria-label="上一站和下一站"
        className={`sticky bottom-0 z-20 border-t-2 ${done ? 'border-ok/50 bg-ok-wash' : 'border-line bg-paper'} shadow-[0_-4px_16px_rgb(0_0_0/0.06)]`}>
        <div className="station-bar mx-auto grid w-full max-w-[1200px] grid-cols-[auto_1fr] items-center gap-3 px-4 py-2.5 sm:flex sm:flex-wrap sm:gap-4 sm:px-6 sm:py-4 lg:px-10">
          {prev
            ? <Btn icon="left" href={stationHref(prev.n)} ariaLabel={`上一站：${prev.name}`}>上一站<span className="hidden sm:inline">：{prev.name}</span></Btn>
            : <Btn icon="home" href={href({ page: 'start' })}>回到起點</Btn>}
          <div className="order-first col-span-2 sm:order-none sm:min-w-[12rem] sm:flex-1" aria-live="polite">
            {done ? (
              <p className="flex items-center gap-3 t-lead font-bold text-ok">
                <Icon name="checkCircle" size={34} />
                <span>完成！<span className="t-body font-normal text-text">{doneText}</span></span>
              </p>
            ) : missing ? null : (
              <p className="t-body font-bold">{hint ?? '做完這一站，右邊的按鈕會亮起來。'}</p>
            )}
          </div>
          <div className="flex flex-wrap items-center justify-end gap-3">
            {!missing && !done && action}
            <div className={!missing && !done && action ? 'hidden sm:block' : ''}>{next ? (
              <Btn id="next-station" size={done || !action ? 'lg' : 'md'} tone={done ? 'primary' : 'secondary'} iconRight="right" disabled={nextBlocked}
                ariaLabel={`下一站：${next.name}`} onClick={() => go({ page: 'station', n: next.n })}>
                下一站<span className="hidden sm:inline">：{next.name}</span>
              </Btn>
            ) : (
              // Not done yet: only go back. Clearing the round is for a finished one.
              <Btn id="next-station" size={done || !action ? 'lg' : 'md'} tone={done ? 'primary' : 'secondary'} icon={done ? 'refresh' : 'home'} disabled={nextBlocked}
                onClick={() => { if (done) reset(); go({ page: 'start' }) }}>
                回到起點{done && <span className="hidden sm:inline">，再做一顆</span>}
              </Btn>
            )}</div>
          </div>
        </div>
      </nav>
    </div>
  )
}
