import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, post } from '../../platform/api'
import { whatWords, whenWords, type GateEntry, type PlaybookView } from '../entry'
import { GatePanel } from '../GatePanel'
import { dataOf, useSoft } from '../gapi'
import { Icon } from '../icons'
import { Btn, ChoiceCard, ErrorBox, H2, Notice, Panel, Term, VerdictBadge, Waiting } from '../kit'
import { fmtNum, pointAt } from '../format'
import { href } from '../route'
import { StationFrame } from '../StationFrame'
import { useStore } from '../journey'
import { useEpisode } from './result'

interface Attribution {
  rows?: { entry_id: string; kind?: string; cited?: boolean; turn?: number }[]
  summary?: Record<string, { shown: number; cited: number; episodes: number; success_when_shown: number | null }>
}

/**
 * Good/bad goes through the Action API as operator "human":
 * an open episode is closed with `finish` (success / abandoned + the comment),
 * which is what triggers learning (F2). A closed one gets a note instead.
 */
async function sendFeedback(id: string, verdict: 'good' | 'bad', comment: string, hasFeedbackAction: boolean, open: boolean): Promise<string> {
  const text = comment.trim()
  const summary = text || (verdict === 'good' ? '人工確認：這個結果可以用。' : '人工確認：這個結果不好，需要改進。')
  if (hasFeedbackAction) {
    await api.act(id, 'feedback', { verdict, comment: text }, text)
    return 'feedback'
  }
  if (open) {
    try {
      await api.act(id, 'finish', { outcome: verdict === 'good' ? 'success' : 'abandoned', summary }, text)
      return 'finish'
    } catch { /* fall through: the episode may have closed meanwhile */ }
  }
  await post(`/episodes/${id}/note`, { text: `[human feedback] ${verdict === 'good' ? '好' : '不好'}：${summary}` })
  return 'note'
}

function gateOf(e: GateEntry): 'pass' | 'wait' {
  if (e.verified === true) return 'pass'
  if (e.verified === false) return 'wait'
  return e.status === 'active' ? 'pass' : 'wait'
}

function EntryRow({ e, cited, seen }: { e: GateEntry; cited?: boolean; seen?: boolean }) {
  const gate = gateOf(e)
  return (
    <li className="flex flex-col gap-2 border-b-2 border-line-soft py-3 last:border-b-0">
      <p className="t-body font-bold">{whatWords(e)}</p>
      {whenWords(e) && <p className="t-small text-soft">什麼時候用：{whenWords(e)}</p>}
      <div className="flex flex-wrap items-center gap-3">
        <VerdictBadge v={gate} word={gate === 'pass' ? '通過門檻' : '還在累積證據'} />
        {seen && <span className="inline-flex items-center gap-1 t-small font-bold text-info"><Icon name="eye" size={20} />{cited ? 'AI 有引用這條' : 'AI 有看到這條'}</span>}
        {typeof e.fired === 'number' && <span className="t-small text-soft">用過 {e.fired} 次，對了 {e.correct ?? 0} 次</span>}
        {typeof e.precision_lb === 'number' && <span className="t-small text-soft">系統的把握 {Math.round(e.precision_lb * 100)}%</span>}
        <span className="t-small text-soft">編號 {e.id}</span>
      </div>
    </li>
  )
}

export function S6Teach() {
  const { journey, update } = useStore()
  const qc = useQueryClient()
  const ep = useEpisode(journey.episodeId)
  const meta = useQuery({ queryKey: ['meta'], queryFn: api.meta })
  const [verdict, setVerdict] = useState<'good' | 'bad' | null>(journey.feedback?.verdict ?? null)
  const [comment, setComment] = useState(journey.feedback?.comment ?? '')
  const sent = !!journey.feedback

  const send = useMutation({
    mutationFn: () => sendFeedback(journey.episodeId!, verdict!, comment,
      !!meta.data?.actions.some((a) => a.name === 'feedback'), ep.data?.status === 'open'),
    onSuccess: (via) => {
      update({ feedback: { verdict: verdict!, comment, at: Date.now(), via } })
      qc.invalidateQueries({ queryKey: ['episode', journey.episodeId] })
      qc.invalidateQueries({ queryKey: ['soft'] })
      // The answer to 「系統學到了什麼」 opens below the fold: go there, and take the focus along.
      // The answers arrive a moment later and push the page around, so start from its title.
      setTimeout(() => {
        const el = document.getElementById('learned')
        el?.focus({ preventScroll: true })
        pointAt('learned', 'start')
      }, 200)
    },
  })

  const id = journey.episodeId
  const passed = journey.outcome === 'success'
  const what = `${journey.cell ?? '這顆 cell'}${journey.bestObjective != null ? `，分數 ${fmtNum(journey.bestObjective)}` : ''}`
  const recorded = journey.feedback?.via !== 'finish' ? `你的意見已經加進這筆工作紀錄：${what}。`
    : journey.feedback.verdict === 'bad' ? `記下 1 筆要改進的例子：${what}。`
    : passed ? `記下 1 筆成功的例子：${what}。` : `記下你的意見：${what}。`
  const playbook = useSoft<PlaybookView>(['playbook', id, sent], sent ? '/knowledge/playbook' : null)
  const attribution = useSoft<Attribution>(['attribution', id, sent], sent && id ? `/knowledge/attribution?episode_id=${id}` : null)
  const predictor = useSoft<{ active_version?: number | null }>(['predictor'], sent ? '/predictor' : null)

  const all = dataOf(playbook.data)?.entries ?? []
  const rows = (dataOf(attribution.data)?.rows ?? []).filter((r) => r.kind !== 'not_briefed')
  const citedIds = new Set(rows.filter((r) => r.cited).map((r) => r.entry_id))
  const seenIds = [...new Set([...rows.map((r) => r.entry_id), ...journey.shownEntries])]
  const seen = seenIds.map((sid) => all.find((e) => e.id === sid)).filter(Boolean) as GateEntry[]
  const touched = all.filter((e) => !seenIds.includes(e.id) && e.evidence?.some((v) => v.episode === id))
  // Only an AI run reads the predictor; for the others, say which version is current.
  const aiUsedPredictor = journey.predictorVersion != null
  const usedVersion = journey.predictorVersion
    ?? (ep.data?.versions as Record<string, unknown> | undefined)?.predictor
    ?? dataOf(predictor.data)?.active_version

  return (
    <StationFrame n={6} needs={[3]}
      todo="按「好」或「不好」。想的話，寫一句話。再按「送出意見」。"
      look="送出後，看「系統學到了什麼」。"
      where="你的意見會存進這次的工作紀錄，拿來訓練系統。"
      lookTarget={sent ? 'learned' : 'feedback'}
      doneText="謝謝你！系統收到了。"
      hint={!verdict ? '先選「好」或「不好」。' : '按「送出意見」。'}
      action={(
        <Btn tone="primary" size="lg" icon="right" disabled={!verdict || send.isPending} onClick={() => send.mutate()}>
          {send.isPending ? '送出中…' : '送出意見'}
        </Btn>
      )}>

      <section id="feedback" className="g-stack">
        <H2 icon="sparkle">這次的結果，你覺得怎麼樣？</H2>
        <div className="grid gap-4 md:grid-cols-2">
          <ChoiceCard icon="thumbUp" selected={verdict === 'good'} onClick={() => setVerdict('good')} disabled={sent}
            title="好，可以用" line={passed ? '系統會記住：這樣做是對的。' : '系統會記住你的意見。檢查沒通過，所以不會當成好例子。'} />
          <ChoiceCard icon="thumbDown" selected={verdict === 'bad'} onClick={() => setVerdict('bad')} disabled={sent}
            title="不好，要改進" line="系統會記住：下次要換方法。" />
        </div>
        <label className="block">
          <span className="t-lead font-bold">想說一句話嗎？（可以不寫）</span>
          <input type="text" value={comment} onChange={(e) => setComment(e.target.value)} disabled={sent} maxLength={200}
            placeholder="例如：面積可以再小一點"
            className="mt-2 block min-h-[56px] w-full max-w-[40em] rounded-xl border-2 border-edge bg-card px-4 t-body text-text placeholder:text-soft focus:border-info focus:outline-none" />
        </label>
        <ErrorBox error={send.error} onRetry={() => send.mutate()} />
      </section>

      {sent && (
        <Panel className="!border-info/40">
          <section id="learned" tabIndex={-1} className="g-stack [overflow-anchor:none]">
            <H2 icon="book">系統學到了什麼</H2>
            <p className="t-body">
              <b>{recorded}</b>
              {ep.data?.confidential
                ? '這份是客戶設計：只在本機學，不會被匯出，也不會給雲端 AI 看。'
                : '之後會拿來訓練系統。'}
            </p>

            <div>
              <h3 className="t-lead font-bold">AI 這次參考的<Term k="knowledge">知識條目</Term></h3>
              {playbook.isLoading || attribution.isLoading ? <div className="mt-2"><Waiting>正在查…</Waiting></div>
                : seen.length ? (
                  <>
                    <p className="mt-1 t-body text-soft">看了 {seen.length} 條，引用了 {seen.filter((e) => citedIds.has(e.id)).length} 條。<Term k="precision" bare /></p>
                    <ul className="mt-2">{seen.slice(0, 8).map((e) => <EntryRow key={e.id} e={e} seen cited={citedIds.has(e.id)} />)}</ul>
                  </>
                ) : (
                  <p className="mt-2 t-body text-soft">
                    {journey.mode === 'solve' ? '「一鍵求解」不用 AI，所以沒有參考任何條目。' : '這次 AI 沒有拿到知識條目。'}
                  </p>
                )}
            </div>

            <div>
              <h3 className="t-lead font-bold">這次更新的條目</h3>
              {touched.length ? (
                <ul className="mt-2">{touched.slice(0, 8).map((e) => <EntryRow key={e.id} e={e} />)}</ul>
              ) : (
                <p className="mt-2 t-body text-soft">這次沒有。這很正常：同樣的情況要遇到好幾次，系統才會寫下新的建議。</p>
              )}
            </div>

            <div>
              <h3 className="t-lead font-bold">知識要過<Term k="precision">門檻</Term>，才算驗證過</h3>
              <div className="mt-3"><GatePanel closest={1} /></div>
            </div>

            <div className="flex flex-wrap items-center gap-3">
              <Icon name="chart" className="text-info" />
              <span className="t-body">{aiUsedPredictor ? '這次用的' : '現在的'}<Term k="predictor">預測器</Term>：{usedVersion != null ? `第 ${String(usedVersion)} 版` : '還沒有訓練'}</span>
            </div>

            <Notice tone="ok" title="接下來：">
              <p>按右下角「回到起點，再做一顆」。</p>
              <p>想看全部的條目，可以去<a className="mx-1 font-bold text-info underline" href={href({ page: 'knowledge', ep: null })}>知識庫</a>。</p>
            </Notice>
          </section>
        </Panel>
      )}
    </StationFrame>
  )
}
