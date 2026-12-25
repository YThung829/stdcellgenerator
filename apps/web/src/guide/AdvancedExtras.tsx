/** Small guided panels added to two advanced pages: fine-tuning (訓練) and the dev-zone backlog (開發區). */
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { post } from '../platform/api'
import { dataOf, useSoft } from './gapi'
import { Btn, CodeBlock, ErrorBox, H2, NotReady, Notice, Term, VerdictBadge, Waiting, type Verdict } from './kit'

interface WeightVersion { version: string | number; name?: string; base?: string; status?: string; active?: boolean; ollama_model?: string; note?: string; eval?: Record<string, unknown> | null; created_at?: number }

const W_STATUS: Record<string, { v: Verdict; word: string }> = {
  active: { v: 'pass', word: '使用中' }, promoted: { v: 'pass', word: '通過評估' }, candidate: { v: 'wait', word: '等評估' },
  trained: { v: 'wait', word: '訓練好了，還沒部署' }, training: { v: 'wait', word: '訓練中' },
  rejected: { v: 'fail', word: '沒過評估，不採用' }, failed: { v: 'fail', word: '訓練失敗' },
}
const JOB_WORDS: Record<string, string> = { queued: '排隊中', running: '進行中', done: '做完了', failed: '失敗了', error: '失敗了', stopped: '已停止' }

export function WeightsPanel() {
  const qc = useQueryClient()
  const w = useSoft<any>(['weights'], '/weights', 20000)
  const d = dataOf(w.data)
  const versions: WeightVersion[] = Array.isArray(d) ? d : d?.versions ?? []
  const active = d?.active_model ?? d?.active ?? versions.find((v) => v.status === 'active')
  const [jobId, setJobId] = useState<string | null>(null)
  const [sure, setSure] = useState(false)
  const job = useSoft<any>(['weights-job', jobId], jobId ? `/weights/jobs/${jobId}` : null, 3000)

  const exp = useMutation({ mutationFn: () => post<any>('/weights/export', { include_recovery: true }) })
  const train = useMutation({
    mutationFn: () => post<{ job_id: string }>('/weights/train', { name: `ui-${new Date().toISOString().slice(0, 16)}` }),
    onSuccess: (r) => setJobId(r.job_id),
    onSettled: () => setSure(false),
  })
  const stop = useMutation({ mutationFn: () => post(`/weights/jobs/${jobId}/stop`, {}) })
  const jobStatus = String(dataOf(job.data)?.status ?? '')
  const activate = useMutation({
    mutationFn: (v: string | number) => post(`/weights/${v}/activate`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['soft', 'weights'] }),
  })

  return (
    <section className="border-b-2 border-line bg-paper px-6 py-4">
      <div className="mx-auto max-w-[1200px] g-stack">
        <H2 icon="sparkle"><Term k="finetune">微調</Term>本機 AI 模型</H2>
        <p className="t-body">用驗證過的好例子，再訓練本機的 AI。訓練很久，建議晚上 7 點以後再跑。</p>
        {w.isLoading ? <Waiting>讀取中…</Waiting>
          : w.data?.state !== 'ok' ? <NotReady what="微調功能" state={w.data?.state} onRetry={() => w.refetch()} />
          : (
            <>
              <p className="t-lead">使用中的模型：<b>{active ? String(active.name ?? active.version ?? active) : '還沒有（用原本的模型）'}</b></p>
              {versions.length > 0 && (
                <ul className="g-stack !gap-2">
                  {versions.slice(0, 6).map((v) => {
                    const st = v.active ? W_STATUS.active : W_STATUS[v.status ?? ''] ?? { v: 'wait' as Verdict, word: v.status ?? '候選' }
                    return (
                    <li key={String(v.version)} className="flex flex-wrap items-center gap-3 rounded-2xl border-2 border-line bg-card p-3">
                      <span className="t-body font-bold">{v.name ?? `版本 ${v.version}`}</span>
                      <VerdictBadge v={st.v} word={st.word} />
                      {!v.active && v.status === 'promoted' && (
                        <Btn size="sm" icon="check" onClick={() => activate.mutate(v.version)} disabled={activate.isPending}>啟用</Btn>
                      )}
                    </li>
                    )
                  })}
                </ul>
              )}
              <div className="flex flex-wrap gap-3">
                <Btn icon="download" onClick={() => exp.mutate()} disabled={exp.isPending}>{exp.isPending ? '匯出中…' : '1. 匯出訓練資料'}</Btn>
                <Btn icon="play" onClick={() => setSure(true)} disabled={sure || train.isPending || !!jobId}>2. 開始微調</Btn>
              </div>
              {sure && (
                <Notice tone="warn" title="確定要現在開始嗎？" action={(
                  <>
                    <Btn icon="play" onClick={() => train.mutate()} disabled={train.isPending}>{train.isPending ? '正在開始…' : '確定，開始微調'}</Btn>
                    <Btn icon="left" onClick={() => setSure(false)}>先不要</Btn>
                  </>
                )}>
                  <p>微調會跑好幾個小時，電腦會變慢。</p>
                </Notice>
              )}
              {exp.data && <Notice tone="ok" title="訓練資料匯出好了。"><CodeBlock code={JSON.stringify(exp.data, null, 2)} /></Notice>}
              {jobId && (
                <Notice tone={jobStatus === 'done' ? 'ok' : /fail|error/.test(jobStatus) ? 'warn' : 'wait'} title={`微調工作：${JOB_WORDS[jobStatus] ?? (jobStatus || '讀取中…')}`}
                  action={/queued|running/.test(jobStatus) && <Btn icon="stop" onClick={() => stop.mutate()} disabled={stop.isPending}>停下來</Btn>}>
                  <p>{jobStatus === 'done' ? '訓練好了。還要通過評估，才會採用。' : /fail|error/.test(jobStatus) ? String(dataOf(job.data)?.error || '請把工作編號給工程師。') : '可以離開這一頁，工作會繼續跑。'}</p>
                  <p className="t-small text-soft">工作編號 {jobId}</p>
                </Notice>
              )}
              <ErrorBox error={exp.error ?? train.error ?? activate.error} />
            </>
          )}
      </div>
    </section>
  )
}

interface BacklogItem { id?: string; kind?: string; title?: string; detail?: string; episodes?: string[]; count?: number; prompt?: string; suggestion?: string }

export function DevBacklog() {
  const b = useSoft<any>(['devzone-backlog'], '/devzone/backlog', 30000)
  const d = dataOf(b.data)
  const items: BacklogItem[] = Array.isArray(d) ? d : d?.items ?? d?.backlog ?? []
  return (
    <div className="mx-auto max-w-[1100px] px-6 py-6 g-stack">
      <H2 icon="list">開發區待辦</H2>
      <p className="t-body">系統發現的知識缺口：常被放寬的規則、組不起來的積木、卡住的 cell。每一項都附一段可以直接貼給 agent 的話。</p>
      {b.isLoading ? <Waiting>讀取中…</Waiting>
        : b.data?.state !== 'ok' ? <NotReady what="開發區待辦" state={b.data?.state} onRetry={() => b.refetch()} />
        : items.length === 0 ? <Notice tone="ok" title="目前沒有待辦。"><p>系統沒有發現新的缺口。</p></Notice>
        : (
          <ul className="g-stack">
            {items.map((it, i) => (
              <li key={it.id ?? i} className="rounded-3xl border-2 border-line bg-card p-5 g-stack !gap-2">
                <p className="t-lead font-bold">{it.title ?? it.kind}</p>
                {it.detail && <p className="t-body text-soft">{it.detail}</p>}
                {typeof it.count === 'number' && <p className="t-small text-soft">出現 {it.count} 次</p>}
                {it.episodes && it.episodes.length > 0 && (
                  <p className="t-small text-soft">相關紀錄：{it.episodes.slice(0, 4).map((e) => (
                    <a key={e} href={`#/workbench/${e}`} className="mr-3 inline-block py-1 font-bold text-info underline">{e}</a>
                  ))}{it.episodes.length > 4 ? `等 ${it.episodes.length} 筆` : ''}</p>
                )}
                {(it.suggestion ?? it.prompt) && (
                  <>
                    <p className="t-body font-bold">貼給 agent 的話：</p>
                    <CodeBlock wrap code={(it.suggestion ?? it.prompt)!} label="複製給 agent" />
                  </>
                )}
              </li>
            ))}
          </ul>
        )}
    </div>
  )
}

