/**
 * The precision gate, explained kindly. The gate is strict on purpose, so
 * 「0 條通過」 is the normal state of a young system -- this says so, shows the
 * rule in words, and shows how far the closest suggestions have come.
 */
import { Icon } from './icons'
import { NotReady, Notice, Waiting } from './kit'
import { dataOf, useSoft } from './gapi'
import { fmtNum } from './format'
import { perfectRunsNeeded, whatWords, whenWords, type GateEntry, type PlaybookView } from './entry'

/** Lower bound against the gate: one bar, one mark for the gate, and the figure in words beside it. */
export function GateMeter({ value, gate }: { value: number; gate: number }) {
  const pct = Math.round(value * 100), g = Math.round(gate * 100)
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
      <div className="relative h-4 w-full max-w-[20rem] rounded-full bg-line-soft" role="img" aria-label={`把握 ${pct}%，門檻 ${g}%`}>
        <div className={`h-full rounded-full ${pct >= g ? 'bg-ok' : 'bg-info'}`} style={{ width: `${pct}%` }} />
        <span className="absolute -bottom-1 -top-1 w-[3px] rounded bg-text" style={{ left: `calc(${g}% - 1px)` }} />
      </div>
      <span className="t-small font-bold">把握 {pct}%<span className="font-normal text-soft">（門檻 {g}%）</span></span>
    </div>
  )
}

function GatePanelBody({ view, closest }: { view: PlaybookView; closest: number }) {
  const gate = view.gate
  const support = gate?.min_support ?? 5, need = gate?.min_precision ?? 0.8
  const verified = view.entries.filter((e) => e.verified)
  const tried = view.entries.filter((e) => !e.verified && (e.fired ?? 0) > 0)
  const fresh = view.entries.length - verified.length - tried.length
  // Only suggestions about an action can pass; free-text insights stay ideas to try.
  const near: GateEntry[] = view.entries
    .filter((e) => !e.verified && e.action && e.status !== 'avoid' && (e.precision_lb ?? 0) > 0)
    .sort((a, b) => (b.precision_lb ?? 0) - (a.precision_lb ?? 0)).slice(0, closest)
  const stats: [string, number, string][] = [
    ['通過門檻', verified.length, 'AI 會優先照做'],
    ['正在累積證據', tried.length, 'AI 當成參考'],
    ['還沒被用過', fresh, '等下一次機會'],
  ]
  return (
    <div className="g-stack">
      <dl className="grid gap-3 sm:grid-cols-3">
        {stats.map(([t, n, line]) => (
          <div key={t} className="rounded-2xl border-2 border-line-soft bg-paper p-4">
            <dt className="t-body font-bold">{t}</dt>
            <dd><span className="t-num font-bold">{fmtNum(n)}</span> 條<span className="block t-small text-soft">{line}</span></dd>
          </div>
        ))}
      </dl>
      {verified.length === 0 ? (
        <Notice tone="info" title="現在 0 條通過。這是正常的。">
          <p>門檻是故意設嚴的，怕系統學錯。</p>
          <p>一條建議至少要用過 {support} 次，而且系統有 {Math.round(need * 100)}% 以上的把握。</p>
          <p>就算每次都對，也要對大約 {perfectRunsNeeded(gate)} 次才會通過。</p>
          <p><b>同一個做法每多試一次，證據就多一點。</b></p>
        </Notice>
      ) : (
        <Notice tone="ok" title={`有 ${verified.length} 條建議通過門檻。`}>
          <p>通過的條件：至少用過 {support} 次，而且系統有 {Math.round(need * 100)}% 以上的把握。</p>
        </Notice>
      )}
      {near.length > 0 && (
        <div>
          <h3 className="t-lead font-bold">離門檻最近的 {near.length} 條</h3>
          <ul className="mt-1">
            {near.map((e) => (
              <li key={e.id} className="flex flex-col gap-2 border-b-2 border-line-soft py-3 last:border-b-0">
                <p className="t-body font-bold">{whatWords(e)}</p>
                <GateMeter value={e.precision_lb ?? 0} gate={need} />
                <p className="t-small text-soft">
                  <Icon name="clock" size={18} className="mr-1 inline-block align-[-3px]" />
                  用過 {e.fired} 次，對了 {e.correct ?? 0} 次。{whenWords(e) && <>什麼時候用：{whenWords(e)}。</>}編號 {e.id}
                </p>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

export function GatePanel({ closest = 3 }: { closest?: number }) {
  const pb = useSoft<PlaybookView>(['playbook-gate'], '/knowledge/playbook', 30000)
  const d = dataOf(pb.data)
  if (pb.isLoading) return <Waiting>正在查知識庫…</Waiting>
  if (!d) return <NotReady what="知識庫" state={pb.data?.state} onRetry={() => pb.refetch()} />
  return <GatePanelBody view={d} closest={closest} />
}
