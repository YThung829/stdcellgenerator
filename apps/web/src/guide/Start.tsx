/** 「從這裡開始」: the station map, where you are, and the advanced tools below. */
import { useState } from 'react'
import { Icon } from './icons'
import { Btn, H2, Notice } from './kit'
import { ADVANCED_PAGES, STATIONS, go, href, stationHref } from './route'
import { currentStation, noLayout, stationDone, useStore } from './journey'
import { processName } from './process'

export function AdvancedCards() {
  return (
    <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
      {ADVANCED_PAGES.map((a) => (
        <li key={a.key}>
          <a href={a.key === 'status' || a.key === 'agents' ? href({ page: a.key }) : href({ page: a.key, ep: null })}
            className="flex h-full items-start gap-4 rounded-2xl border-2 border-line bg-card p-5 no-underline hover:border-soft hover:bg-paper">
            <span className="rounded-xl bg-line-soft p-2.5 text-text"><Icon name={a.icon} size={26} /></span>
            <span>
              <span className="block t-lead font-bold text-text">{a.name}</span>
              <span className="block t-body text-soft">{a.line}</span>
            </span>
          </a>
        </li>
      ))}
    </ul>
  )
}

export function Start() {
  const { journey, update, reset } = useStore()
  const cur = currentStation(journey)
  const started = journey.cells.length > 0
  // Starting over drops this round's progress: ask first when there is any.
  const [ask, setAsk] = useState<'tour' | 'clear' | null>(null)
  const startTour = () => { reset(); update({ tour: true }); go({ page: 'station', n: 1 }) }
  const wantTour = () => (started ? setAsk('tour') : startTour())
  const confirmed = () => { if (ask === 'tour') startTour(); else reset(); setAsk(null) }

  return (
    <div className="mx-auto w-full max-w-[1200px] px-4 pb-16 pt-6 sm:px-6 lg:px-10 lg:pt-8">
      <header className="g-stack !gap-3">
        <h1 className="t-h1 font-bold">從這裡開始</h1>
        <p className="t-lead">把電路變成排好的版面。一共 6 站，照順序走就好。</p>
      </header>

      <div className="mt-6 flex flex-wrap items-center gap-4">
        {started && cur <= 6 ? (
          <>
            <Btn tone="primary" size="lg" iconRight="right" href={stationHref(cur)}>繼續：第 {cur} 站 {STATIONS[cur - 1].name}</Btn>
            <Btn icon="map" onClick={wantTour}>第一次用？跟著做</Btn>
          </>
        ) : (
          <>
            <Btn tone="primary" size="lg" icon="map" onClick={wantTour}>第一次用？跟著做</Btn>
            <Btn iconRight="right" href={stationHref(1)}>我會用，直接開始</Btn>
          </>
        )}
      </div>

      {ask && (
        <div className="mt-6">
          <Notice tone="warn" title="要重新開始嗎？" action={(
            <>
              <Btn icon="refresh" onClick={confirmed}>重新開始</Btn>
              <Btn icon="left" onClick={() => setAsk(null)}>不要，回去</Btn>
            </>
          )}>
            <p>這次走到哪裡，會清掉。</p>
            <p>做好的結果不會不見，都在<a className="mx-1 font-bold text-info underline" href={href({ page: 'episodes', ep: null })}>工作紀錄</a>。</p>
          </Notice>
        </div>
      )}

      {started && (
        <div className="mt-6 flex flex-wrap items-center gap-4 rounded-2xl border-2 border-line bg-card p-5">
          <Icon name="flag" className="text-brand" />
          <p className="min-w-0 flex-1 basis-64 !max-w-none t-body">
            <b>這一次：</b>{journey.cell ?? `上傳的電路檔，有 ${journey.cells.length} 個 cell，還沒選`}
            {journey.preset && <>，{processName(journey.preset)}</>}
            {journey.runFinished && <>，{journey.outcome === 'success' ? '已排好並通過檢查' : noLayout(journey) ? '這次沒有找到排法' : '已排完，但有檢查沒通過'}</>}
            。{cur > 6 && '六站都完成了！'}
          </p>
          <Btn size="sm" icon="refresh" onClick={() => setAsk('clear')}>清除，重新開始</Btn>
        </div>
      )}

      <section aria-labelledby="path-title" className="mt-10">
        <H2 icon="map"><span id="path-title">六個站</span></H2>
        <ol className="mt-5 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {STATIONS.map((s) => {
            const done = stationDone(journey, s.n)
            const here = s.n === cur
            return (
              <li key={s.n}>
                <a href={stationHref(s.n)} aria-current={here ? 'step' : undefined}
                  className={`flex h-full items-start gap-5 rounded-3xl border-2 p-6 no-underline transition-colors
                    ${here ? 'border-brand bg-brand-tint shadow-[inset_0_0_0_2px_var(--color-brand)]' : done ? 'border-ok/50 bg-card hover:bg-paper' : 'border-line bg-card hover:border-soft hover:bg-paper'}`}>
                  <span className={`flex h-16 w-16 shrink-0 items-center justify-center rounded-full border-[3px] t-h2 font-bold
                    ${here ? 'border-brand bg-brand text-white' : done ? 'border-ok bg-ok-tint text-ok' : 'border-line bg-paper text-soft'}`}>
                    {done && !here ? <Icon name="check" size={34} /> : s.n}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-2 t-lead font-bold text-text"><Icon name={s.icon} />{s.name}</span>
                    <span className="mt-1 block t-body text-soft">{s.line}</span>
                    <span className="mt-2 block t-body font-bold">
                      {here ? <span className="text-brand-dark">▶ 你在這裡</span> : done ? <span className="text-ok">✓ 完成</span> : <span className="text-soft">還沒開始</span>}
                    </span>
                  </span>
                </a>
              </li>
            )
          })}
        </ol>
      </section>

      <section aria-labelledby="adv-title" className="mt-14">
        <H2 icon="grid"><span id="adv-title">進階工具</span></H2>
        <p className="mt-2 t-body text-soft">給熟悉系統的人。第一次用可以先跳過。</p>
        <div className="mt-5"><AdvancedCards /></div>
      </section>
    </div>
  )
}
