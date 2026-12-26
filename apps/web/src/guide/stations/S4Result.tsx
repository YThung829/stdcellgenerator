import { useState } from 'react'
import { imageUrl } from '../../platform/api'
import { LayoutView } from '../../platform/LayoutView'
import { Icon } from '../icons'
import { Btn, ErrorBox, H2, Notice, Term, VerdictBadge, Waiting } from '../kit'
import { stationHref } from '../route'
import { StationFrame } from '../StationFrame'
import { useStore } from '../journey'
import { processName } from '../process'
import { bestOf, num, threeChecks, useBestRecord, useEpisode } from './result'
import { fmtNum } from '../format'

const CHECK_NAME = { solver: ['solver', '求解'], structure: ['structure', '結構'], lvs: ['lvs', '邏輯 LVS'] } as const

/** Longer or shorter, more or fewer: each number has its own word. */
const WORSE: Record<string, [string, string]> = { wirelength: ['短', '長'], via: ['少', '多'], objective: ['低', '高'] }

function Compare({ term, mine, record }: { term: string; mine: number | null; record: number | null }) {
  const [less, more] = WORSE[term] ?? ['小', '大']
  if (mine == null) return <span className="text-soft">—</span>
  if (record == null) return <span className="text-soft">還沒有紀錄可以比</span>
  if (mine === record) {
    return <span className="inline-flex items-center gap-2 font-bold text-ok"><Icon name="check" size={22} />和紀錄一樣好</span>
  }
  const pct = Math.round((Math.abs(mine - record) / Math.abs(record || 1)) * 100)
  if (pct < 1) {
    return <span className="inline-flex items-center gap-2 font-bold text-ok"><Icon name="check" size={22} />幾乎一樣（差不到 1%）</span>
  }
  return mine < record
    ? <span className="inline-flex items-center gap-2 font-bold text-ok"><Icon name="checkCircle" size={22} />比紀錄{less} {pct}%（更好）</span>
    : <span className="inline-flex items-center gap-2 text-soft"><Icon name="chart" size={22} />比紀錄{more} {pct}%</span>
}

export function S4Result() {
  const { journey, update } = useStore()
  const ep = useEpisode(journey.episodeId)
  const best = bestOf(ep.data)
  const record = useBestRecord(ep.data)
  const [imgFailed, setImgFailed] = useState<number | null>(null)
  const [big, setBig] = useState(false)
  const checks = threeChecks(best)
  const allPass = checks.every((c) => c.verdict === 'pass')
  const relaxed = (best?.verifier?.checks?.rules_intact as { relaxed?: string[] } | undefined)?.relaxed
  const clean = allPass && !relaxed?.length
  // The factory's own rules: not connected yet, and the reader must know that before trusting the layout.
  const drc = best?.verifier?.checks?.drc?.pass
  const m = best?.metrics as Record<string, unknown> | undefined
  const rm = record.best?.metrics as Record<string, unknown> | undefined
  const recObj = record.best?.objective ?? (record.rival?.best_objective as number | null | undefined) ?? null
  // A tie is a tie: only a strictly lower score (or the first run ever) is a new record.
  // And only a result that passed every check can hold one.
  const recordWord = best?.objective == null || record.loading || !clean ? null
    : recObj == null ? '第一筆紀錄' : best.objective < recObj ? '新的最佳紀錄' : best.objective === recObj ? '追平最佳紀錄' : null

  const gap = best?.objective != null && recObj ? (best.objective - recObj) / Math.abs(recObj) : null
  const verdictLine = gap == null || record.loading ? null
    : gap < 0 ? (clean ? '比最佳紀錄還要好。' : null) : gap === 0 ? '和最佳紀錄一樣好。' : gap < 0.01 ? '和最佳紀錄幾乎一樣好。'
    : `分數比最佳紀錄高 ${Math.round(gap * 100)}%。${allPass ? '檢查還是通過的。' : ''}`

  const rows: { term: string; label: string; mine: number | null; rec: number | null; unit?: string }[] = [
    { term: 'area', label: '面積（cell 寬度）', mine: num(m, 'cell_width'), rec: num(rm, 'cell_width') },
    { term: 'wirelength', label: '線長', mine: num(m, 'wirelength'), rec: num(rm, 'wirelength') },
    { term: 'via', label: '通孔', mine: num(m, 'via_count'), rec: num(rm, 'via_count'), unit: '個' },
    { term: 'objective', label: '分數', mine: best?.objective ?? null, rec: recObj },
  ]

  return (
    <StationFrame n={4} needs={[3]}
      todo="看版面圖和三個檢查。看完按「我看完了」。"
      look="三個檢查都是綠色的勾，就是通過。面積和線長越小越好。"
      where="版面圖和數字都存在這次的工作紀錄裡。下一站可以下載。"
      lookTarget="checks"
      hint="看完後，按「我看完了」。"
      speak={best ? `結果：${checks.map((c) => `${CHECK_NAME[c.key][1]}，${c.why}`).join('')}${verdictLine ?? ''}${drc == null ? '還沒有做工廠規則檢查，送工廠前要另外做。' : ''}` : ''}
      action={best && <Btn tone="primary" size="lg" icon="check" onClick={() => update({ seen4: true })}>我看完了</Btn>}
      doneText={clean ? '三個檢查都通過了。' : '你看過結果了。'}>

      {ep.isLoading ? <Waiting>正在讀取結果…</Waiting>
        : ep.error ? <ErrorBox error={ep.error} onRetry={() => ep.refetch()} />
        : !best ? (
          <Notice tone="warn" title="這筆紀錄還沒有結果。"
            action={<Btn tone="primary" icon="left" href={stationHref(3)}>回第 3 站</Btn>}>
            <p>回第 3 站，再按一次「啟動」。</p>
          </Notice>
        ) : (
          <>
            <p className="t-lead"><b>{ep.data?.initial_config.cell}</b>，製程 <b>{processName(ep.data?.initial_config.preset)}</b>。</p>

            <div className={`grid gap-6 ${big ? '' : 'xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]'}`}>
              <section id="layout-image" className="rounded-3xl border-2 border-line bg-card p-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <H2 icon="grid">版面圖</H2>
                  <Btn size="sm" icon={big ? 'left' : 'eye'} pressed={big} onClick={() => setBig((b) => !b)}>{big ? '縮小' : '放大看'}</Btn>
                </div>
                <div className="mt-3 overflow-hidden rounded-2xl border-2 border-line-soft bg-white">
                  {imgFailed === best.event_id
                    ? <div className="p-3"><LayoutView layout={ep.data?.state?.layout ?? null} height={380} /></div>
                    : <img src={imageUrl(best.event_id)} alt={`${ep.data?.initial_config.cell} 的版面圖`}
                        className={`mx-auto w-full object-contain ${big ? '' : 'max-h-[460px]'}`} onError={() => setImgFailed(best.event_id)} />}
                </div>
                <p className="mt-3 t-body text-soft">灰色的格子是電晶體。彩色的線是走線。一種顏色就是同一條線路（圖右上角有名字）。</p>
              </section>

              <section id="checks" className="rounded-3xl border-2 border-line bg-card p-5">
                <H2 icon="checkCircle">三個檢查</H2>
                <ul className="mt-3">
                  {checks.map((c) => (
                    <li key={c.key} className="flex flex-col gap-1 border-b-2 border-line-soft py-4 last:border-b-0">
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <span className="t-lead font-bold"><Term k={CHECK_NAME[c.key][0]}>{CHECK_NAME[c.key][1]}</Term></span>
                        <VerdictBadge v={c.verdict} />
                      </div>
                      <p className="t-body text-soft">{c.why}</p>
                    </li>
                  ))}
                </ul>
                <p className={`mt-2 rounded-xl p-3 t-body ${drc === false ? 'bg-bad-tint' : 'bg-line-soft'}`}>
                  <b><Term k="drc">DRC（工廠規則）</Term>：{drc == null ? '還沒有檢查。' : drc ? '通過。' : '沒通過。'}</b>
                  {drc == null && '系統還沒接上這個檢查。送工廠前，要另外做。'}
                </p>
                {relaxed?.length ? (
                  <p className="mt-2 rounded-xl bg-warn-tint p-3 t-body"><b>注意：</b>有規則被暫時放寬了（{relaxed.join('、')}）。這個結果不算正式通過。</p>
                ) : null}
              </section>
            </div>

            {clean
              ? <Notice tone="ok" title="三個檢查都通過了。">
                  <p>線沒有斷，接法也和電路檔一樣。</p>
                  {drc == null && <p>送工廠前，還要另外做 DRC 檢查。</p>}
                </Notice>
              : allPass ? <Notice tone="warn" title="檢查過了，但有規則被放寬。" action={<Btn icon="left" href={stationHref(3)}>回第 3 站再試一次</Btn>}>
                  <p>這個結果不算正式通過。可以再排一次，或先看看就好。</p>
                </Notice>
              : <Notice tone="warn" title="還有檢查沒通過。" action={<Btn icon="left" href={stationHref(3)}>回第 3 站再試一次</Btn>}>
                  <p>可以回第 3 站，改用「AI 幫我做」。也可以先繼續，拿檔案看看。</p>
                </Notice>}

            <section id="numbers" className="rounded-3xl border-2 border-line bg-card p-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <H2 icon="chart">數字：和<Term k="best">最佳紀錄</Term>比</H2>
                {recordWord && <VerdictBadge v="pass" word={recordWord} />}
              </div>
              {verdictLine && <p className="mt-2 t-lead font-bold">{verdictLine}</p>}
              <p className="mt-1 t-body text-soft">每一個數字都是越小越好。</p>
              <div className="mt-3 overflow-x-auto">
                <table className="w-full min-w-[640px] border-collapse text-left t-body">
                  <thead>
                    <tr className="border-b-2 border-line">
                      <th scope="col" className="py-3 pr-4">項目</th>
                      <th scope="col" className="py-3 pr-4">這一次</th>
                      <th scope="col" className="py-3 pr-4">最佳紀錄</th>
                      <th scope="col" className="py-3">比較</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.term} className="border-b-2 border-line-soft last:border-b-0">
                        <th scope="row" className="py-3 pr-4 font-bold"><Term k={r.term}>{r.label}</Term></th>
                        <td className="py-3 pr-4 t-lead font-bold">{fmtNum(r.mine)}{r.mine != null && r.unit ? ` ${r.unit}` : ''}</td>
                        <td className="py-3 pr-4">{record.loading ? '讀取中…' : fmtNum(r.rec)}</td>
                        <td className="py-3"><Compare term={r.term} mine={r.mine} record={r.rec} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {!record.loading && !record.rival && <p className="mt-3 t-body text-soft">系統裡還沒有同一顆 cell、同一種製程的其他紀錄。這次就是第一筆。</p>}
            </section>
          </>
        )}
    </StationFrame>
  )
}
