import { useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { api } from '../../platform/api'
import { Icon } from '../icons'
import { Btn, ChoiceCard, ErrorBox, H2, Notice, Panel } from '../kit'
import { href, stationHref } from '../route'
import { startRun, stopRun, useRun, type Line, type RunState } from '../run'
import { bringIntoView, fmtNum } from '../format'
import { StationFrame } from '../StationFrame'
import { noLayout, useStore, type Mode } from '../journey'
import { processName } from '../process'

const TIME_LIMIT = 60

function LineRow({ l }: { l: Line }) {
  // A step is a heading for the lines under it, not a task of its own.
  if (l.key.startsWith('step-')) {
    return <li className="border-b-2 border-line-soft pb-1 pt-4 t-body font-bold text-brand">{l.title}</li>
  }
  const look = l.state === 'ok' ? { icon: 'checkCircle' as const, cls: 'text-ok', word: '完成' }
    : l.state === 'bad' ? { icon: 'xCircle' as const, cls: 'text-bad', word: '沒成功' }
    : l.state === 'run' ? { icon: 'clock' as const, cls: 'text-warn', word: '正在做' }
    : { icon: l.icon, cls: 'text-info', word: '' }
  return (
    <li className="flex items-start gap-4 border-b-2 border-line-soft py-3 last:border-b-0">
      <Icon name={look.icon} size={28} className={`mt-0.5 ${look.cls}`} />
      <div className="min-w-0 flex-1">
        <p className="t-body font-bold">
          {l.title}
          {look.word && <span className={`ml-3 t-small font-bold ${look.cls}`}>{look.word}</span>}
        </p>
        {l.detail && <p className="t-body whitespace-pre-wrap text-soft">{l.detail}</p>}
      </div>
    </li>
  )
}

const clock = (sec: number) => (sec < 60 ? `${sec} 秒` : `${Math.floor(sec / 60)} 分${sec % 60 ? ` ${sec % 60} 秒` : '鐘'}`)

/**
 * The news, always in the same place at the top: what it does now, the best
 * result so far, and the time. The full list below grows out of sight.
 */
function News({ run, elapsed }: { run: RunState; elapsed: number }) {
  const now = [...run.lines].reverse().find((l) => l.state === 'run' && !l.key.startsWith('step-'))
  const best = run.snapshot.best_objective
  const verified = run.snapshot.verified === true
  const long = elapsed >= (run.mode === 'agent' ? 180 : TIME_LIMIT + 15)
  return (
    <div className="mt-4 flex items-start gap-4 rounded-2xl border-2 border-line bg-paper p-5">
      <Icon name="clock" size={30} className="text-warn" />
      <div className="min-w-0 flex-1 g-stack !gap-1.5">
        {/* Only the news is announced; the seconds would be read out every five. */}
        <div aria-live="polite" className="g-stack !gap-1.5">
          <p className="t-lead font-bold">現在：{run.stopping ? '正在停下來' : now ? now.title : run.mode === 'agent' ? 'AI 在想下一步' : '準備中'}。</p>
          {typeof best === 'number' && (
            <p className="flex items-start gap-2 t-body font-bold">
              <Icon name={verified ? 'checkCircle' : 'alert'} size={24} className={`mt-1 ${verified ? 'text-ok' : 'text-warn'}`} />
              <span>目前最好：分數 {fmtNum(best)}，{verified ? '檢查通過' : '但有檢查沒通過'}。</span>
            </p>
          )}
        </div>
        {verified && run.mode === 'agent' && !run.stopping && <p className="t-body">AI 還在找更好的。不想等的話，按「停下來」，就用這個結果。</p>}
        <p className="t-body text-soft">
          已經過了 {clock(elapsed)}。
          {long ? '比平常久一點。可以等，也可以按「停下來」。' : run.mode === 'agent' ? '通常要 1 到 3 分鐘。' : '通常 10 到 30 秒會好。'}
        </p>
      </div>
    </div>
  )
}

export function S3Run() {
  const { journey, update } = useStore()
  const run = useRun()
  const [mode, setMode] = useState<Mode>(journey.mode ?? 'solve')
  const [elapsed, setElapsed] = useState(0)
  const running = run.phase === 'running'

  // A calm clock: updates every 5 s, never animates.
  useEffect(() => {
    if (!running || !run.startedAt) return
    setElapsed(Math.round((Date.now() - run.startedAt) / 1000))
    const t = setInterval(() => setElapsed(Math.round((Date.now() - run.startedAt!) / 1000)), 5000)
    return () => clearInterval(t)
  }, [running, run.startedAt])

  const begin = () => {
    if (!journey.cell || !journey.preset || mode === 'manual') return
    update({ mode, episodeId: null, runFinished: false, outcome: null, bestObjective: null, files: [], predictorVersion: null, shownEntries: [], seen4: false, got5: false, feedback: null })
    // Bring the live view into sight: it starts below the fold.
    setTimeout(() => {
      const el = document.getElementById('live-view')
      if (!el) return
      el.focus({ preventScroll: true })
      bringIntoView(el)
    }, 150)
    startRun({
      mode, cell: journey.cell, preset: journey.preset, netlistId: journey.netlistId, confidential: journey.confidential,
      timeLimit: TIME_LIMIT, presetLabel: processName(journey.preset),
      onEpisode: (id) => update({ episodeId: id }),
      onFinish: (r) => update({
        episodeId: r.episode_id ?? null, runFinished: !!r.episode_id,
        outcome: r.verified ? 'success' : r.outcome ?? null,
        bestObjective: r.best_objective ?? null, files: r.files ?? [],
        predictorVersion: r.predictor_version ?? null, shownEntries: r.shown_entry_ids ?? [],
      }),
    })
  }

  // 我自己來: open an episode and hand over to the workbench.
  const manual = useMutation({
    mutationFn: () => api.createEpisode({
      task: `人工排版 ${journey.cell}`, confidential: journey.confidential,
      config: { preset: journey.preset!, cell: journey.cell!, netlist_id: journey.netlistId, time_limit: TIME_LIMIT },
    }),
    onSuccess: (ep) => {
      update({ mode: 'manual', episodeId: ep.id, runFinished: false, outcome: null, bestObjective: null, files: [], predictorVersion: null, shownEntries: [], seen4: false, got5: false, feedback: null })
      window.location.hash = href({ page: 'workbench', ep: ep.id })
    },
  })
  const manualEp = useQuery({
    queryKey: ['episode', journey.episodeId],
    queryFn: () => api.episode(journey.episodeId!),
    enabled: journey.mode === 'manual' && !!journey.episodeId,
    refetchInterval: 5000,
  })
  const manualBest = manualEp.data?.state?.best_result
  const manualOpen = mode === 'manual' && journey.mode === 'manual' && !!journey.episodeId
  const toWorkbench = href({ page: 'workbench', ep: journey.episodeId })

  const failed = noLayout(journey) && !running
  const doneText = journey.runFinished
    ? journey.outcome === 'success' ? '排好了，而且通過檢查。' : '排完了，但有檢查沒通過。到下一站看原因。'
    : undefined

  return (
    <StationFrame n={3} needs={[1, 2]}
      todo={mode === 'manual' ? '到工作台自己排。排好後回來，按「我做完了」。' : '選一種做法，再按「啟動」。'}
      look="看「現在在做什麼」。每一步都會用白話寫出來。"
      where="結果會存成一筆工作紀錄。下一站可以看，第 5 站可以下載。"
      lookTarget="live-view"
      doneText={doneText}
      hint={failed ? '這次沒有找到排法。看上面的建議。' : run.stopping && running ? '正在停下來，請等幾秒。' : running ? '正在排版，請稍等。'
        : manualOpen ? (manualBest ? '工作台有結果了。按「我做完了」。' : '工作台還沒有結果。回去按「執行並求解」。')
        : mode === 'manual' ? '按「打開工作台」。' : '選一種做法，再按「啟動」。'}
      action={running ? <Btn key="stop" icon="stop" size="lg" tone="danger" onClick={stopRun} disabled={run.stopping}>{run.stopping ? '正在停…' : '停下來'}</Btn>
        : failed ? <Btn key="again" icon="refresh" onClick={begin}>再試一次</Btn>
        : manualOpen && manualBest ? (
          <Btn key="manual-done" tone="primary" size="lg" icon="check"
            onClick={() => update({ runFinished: true, bestObjective: manualBest.objective, outcome: manualBest.verifier?.pass ? 'success' : 'unverified' })}>我做完了</Btn>
        ) : manualOpen ? <Btn key="manual-back" tone="primary" size="lg" icon="hand" href={toWorkbench}>回到工作台</Btn>
        : mode === 'manual' ? (
          <Btn key="manual" tone="primary" size="lg" icon="hand" onClick={() => manual.mutate()} disabled={manual.isPending}>
            {manual.isPending ? '正在打開…' : '打開工作台'}
          </Btn>
        ) : <Btn key="go" tone="primary" size="lg" icon="play" onClick={begin}>啟動</Btn>}>

      <p className="t-lead">要排的是 <b>{journey.cell}</b>，製程是 <b>{processName(journey.preset)}</b>。</p>

      <section className="grid gap-4 lg:grid-cols-3" aria-label="三種做法">
        <ChoiceCard icon="sparkle" selected={mode === 'agent'} onClick={() => setMode('agent')} disabled={running}
          title="AI 幫我做" line="AI 一步一步做。每一步都用白話告訴你。大約 1 到 3 分鐘。" />
        <ChoiceCard icon="bolt" selected={mode === 'solve'} onClick={() => setMode('solve')} disabled={running}
          tag="最快" title="一鍵求解" line={`直接求解一次。最多 ${TIME_LIMIT} 秒。`} />
        <ChoiceCard icon="hand" selected={mode === 'manual'} onClick={() => setMode('manual')} disabled={running}
          title="我自己來" line="打開工作台，自己一步一步調。給熟手用。" />
      </section>

      {mode === 'agent' && journey.confidential && (
        <Notice tone="info" title="客戶設計只交給本機的 AI。">
          <p>不會傳到雲端。</p>
        </Notice>
      )}

      {/* The one button of this station lives in the bottom bar; once done, a quieter one here runs it again. */}
      {journey.runFinished && !failed && !running && !manualOpen && (
        <div className="flex flex-wrap items-center gap-4">
          {mode === 'manual'
            ? <Btn icon="hand" onClick={() => manual.mutate()} disabled={manual.isPending}>打開工作台</Btn>
            : mode === journey.mode ? <Btn icon="refresh" onClick={begin}>再排一次</Btn>
            : <Btn icon="play" onClick={begin}>啟動</Btn>}
          <p className="t-body text-soft">已經有結果了。再排一次，會換成新的結果。</p>
        </div>
      )}
      <ErrorBox error={manual.error} onRetry={() => manual.mutate()} />

      {manualOpen && (
        <Panel>
          <H2 icon="hand">你在工作台的紀錄</H2>
          <p className="mt-2 t-body">紀錄編號：<code>{journey.episodeId}</code></p>
          <div className="mt-4 g-stack">
            {manualBest
              ? <Notice tone="ok" title="工作台裡已經有結果了。"><p>還想再調，就回到工作台。</p></Notice>
              : <p className="t-body">在工作台右邊，按<b>「執行並求解」</b>。有結果後，回到這裡。</p>}
            {(manualBest || journey.runFinished) && <div><Btn icon="hand" href={toWorkbench}>回到工作台</Btn></div>}
          </div>
        </Panel>
      )}

      {mode !== 'manual' && (
        <section id="live-view" tabIndex={-1} className="rounded-3xl border-2 border-info/40 bg-card p-6">
          <H2 icon="eye">現在在做什麼</H2>
          {run.phase === 'idle' && !journey.runFinished && (
            <p className="mt-3 t-body text-soft">還沒開始。按最下面的「啟動」。</p>
          )}
          {run.phase === 'idle' && journey.runFinished && !failed && (
            <p className="mt-3 t-body">上一次已經排好了。可以到下一站看結果，或按「再排一次」。</p>
          )}
          {running && <News run={run} elapsed={elapsed} />}
          {failed && (
            <div className="mt-4">
              <Notice tone="warn" title="這次沒有找到排法。不是你做錯了。" action={journey.preset !== 'FinFET_4T_SH'
                ? <Btn tone="primary" icon="layers" href={stationHref(2)}>回第 2 站，換製程</Btn>
                : mode !== 'agent' ? <Btn tone="primary" icon="sparkle" onClick={() => setMode('agent')}>改用「AI 幫我做」</Btn>
                : <Btn tone="primary" icon="upload" href={stationHref(1)}>回第 1 站，換一顆 cell</Btn>}>
                {journey.preset !== 'FinFET_4T_SH'
                  ? <p>「{processName(journey.preset)}」的空間比較小，這顆 cell 放不下。換成「FinFET 標準款」比較容易成功。</p>
                  : mode !== 'agent' ? <p>這顆 cell 比較難。AI 會多試幾種做法。</p>
                  : <p>這顆 cell 很難。先換一顆小一點的 cell 試試看。</p>}
              </Notice>
            </div>
          )}
          {run.phase === 'stopped' && !failed && (
            <div className="mt-4">
              {run.result
                ? <Notice tone="ok" title="停下來了。已經有一個排好的結果。">
                    <p>分數 {fmtNum(run.result.best_objective)}，{run.result.verified ? '檢查通過' : '但有檢查沒通過'}。到下一站看看。</p>
                  </Notice>
                : <Notice tone="warn" title="停下來了。還沒有結果。">
                    <p>可以再按一次「啟動」。{run.mode === 'agent' && '或改用「一鍵求解」，比較快。'}</p>
                  </Notice>}
            </div>
          )}
          {run.phase === 'error' && (
            <div className="mt-4"><ErrorBox error={new Error(run.error ?? '')} onRetry={begin} /></div>
          )}
          {running && run.aiText && (
            <blockquote className="mt-4 rounded-2xl border-l-[6px] border-info bg-info-tint p-4 t-body">
              <b>AI 正在說：</b>{run.aiText}
            </blockquote>
          )}
          {run.lines.length > 0 && (
            <ol className="mt-4" aria-label="做過的每一步">{run.lines.map((l) => <LineRow key={l.key} l={l} />)}</ol>
          )}
        </section>
      )}
    </StationFrame>
  )
}
