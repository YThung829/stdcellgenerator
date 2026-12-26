import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api } from './api'
import { openRow } from './keys'
import { Timeline } from './Timeline'
import { Btn, Empty, EpisodeStatus, ErrorLine, OperatorBadge, Panel, ago, fmt, inputCls } from './ui'

// The task text and split are the first to go on a narrow screen; the cell,
// who ran it, the outcome and the score are what a row is read for.
const COLS: [string, string][] = [
  ['Cell', ''], ['任務', 'hidden 2xl:table-cell'], ['操作者', ''], ['狀態', ''], ['步數', 'text-right'],
  ['最佳分數', 'text-right'], ['資料集', 'hidden xl:table-cell'], ['時間', ''],
]

/** The episode database: every trajectory, its replay, and its labels. */
export function Episodes({ onOpen }: { onOpen: (id: string) => void }) {
  const [operator, setOperator] = useState('')
  const [status, setStatus] = useState('')
  const [sel, setSel] = useState<string | null>(null)
  const q = new URLSearchParams()
  if (operator) q.set('operator', operator)
  if (status) q.set('status', status)
  const list = useQuery({ queryKey: ['episodes', operator, status], queryFn: () => api.episodes(`?${q}`), refetchInterval: 5000 })

  return (
    <div className="grid h-full min-h-0 grid-rows-2 gap-3 p-3 lg:grid-rows-1 lg:grid-cols-[minmax(0,1fr)_26rem]">
      <Panel title="工作紀錄" bodyClass="flex min-h-0 flex-col"
        actions={
          <>
            <select className={`${inputCls} w-32`} aria-label="誰做的" value={operator} onChange={(e) => setOperator(e.target.value)}>
              <option value="">所有操作者</option>
              {[['human', '人'], ['cloud_model', '雲端老師'], ['local_model', '本機 AI'], ['auto_explore', '自動探索'], ['replay', '重播']].map(([o, t]) => <option key={o} value={o}>{t}</option>)}
            </select>
            <select className={`${inputCls} w-28`} aria-label="狀態" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">所有狀態</option>
              {[['open', '進行中'], ['success', '成功'], ['unverified', '未通過驗證'], ['abandoned', '放棄']].map(([o, t]) => <option key={o} value={o}>{t}</option>)}
            </select>
          </>
        }>
        <div className="min-h-0 flex-1 overflow-auto scroll-thin">
          <table className="w-full text-[13px]">
            <thead className="sticky top-0 bg-ink-900 text-left text-xs text-ink-500">
              <tr>{COLS.map(([h, cls]) => <th key={h} className={`whitespace-nowrap px-3 py-2 font-normal ${cls}`}>{h}</th>)}</tr>
            </thead>
            <tbody>
              {list.data?.episodes.map((e) => (
                <tr key={e.id} {...openRow(() => setSel(e.id))}
                  className={`h-10 cursor-pointer whitespace-nowrap border-t border-ink-800 hover:bg-ink-850/70 ${sel === e.id ? 'bg-accent/[0.08]' : ''}`}>
                  <td className="px-3 font-medium text-ink-100">{e.initial_config.cell}</td>
                  <td className="hidden max-w-[22rem] truncate px-3 text-ink-400 2xl:table-cell" title={e.task}>{e.task}</td>
                  <td className="px-3"><OperatorBadge op={e.operator} /></td>
                  <td className="px-3"><EpisodeStatus status={e.status} /></td>
                  <td className="px-3 text-right text-ink-300">{e.steps}</td>
                  <td className="px-3 text-right text-ink-100">{fmt(e.best_objective)}</td>
                  <td className="hidden px-3 text-ink-400 xl:table-cell">{e.split === 'test' ? '測試集' : '訓練'}{e.confidential ? ' · 機密' : ''}</td>
                  <td className="px-3 text-ink-500">{ago(e.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {list.data?.episodes.length === 0 && <Empty>沒有符合條件的工作紀錄。</Empty>}
        </div>
      </Panel>
      {sel ? <Detail id={sel} onOpen={onOpen} /> : <Panel><Empty>點左邊一筆紀錄，這裡會列出它的每一步。</Empty></Panel>}
    </div>
  )
}

function Detail({ id, onOpen }: { id: string; onOpen: (id: string) => void }) {
  const qc = useQueryClient()
  const ep = useQuery({ queryKey: ['episode', id], queryFn: () => api.episode(id) })
  const [goal, setGoal] = useState('')
  const replay = useMutation({ mutationFn: () => api.replay(id), onSuccess: () => qc.invalidateQueries({ queryKey: ['episodes'] }) })
  const relabel = useMutation({ mutationFn: () => api.relabel(id, goal), onSuccess: () => qc.invalidateQueries({ queryKey: ['episode', id] }) })
  const split = useMutation({
    mutationFn: (s: string) => api.setSplit(id, s),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['episode', id] }); qc.invalidateQueries({ queryKey: ['episodes'] }) },
  })
  const e = ep.data
  if (!e) return <Panel><Empty>載入中…</Empty></Panel>
  return (
    <Panel title={<span className="font-mono">{e.id}</span>} bodyClass="flex min-h-0 flex-col"
      actions={<Btn small tone="primary" onClick={() => onOpen(e.id)}>在工作台開啟</Btn>}>
      <div className="space-y-2 border-b border-ink-800 p-3 text-[13px]">
        <div className="flex items-center gap-2"><EpisodeStatus status={e.status} /><OperatorBadge op={e.operator} />
          <span className="text-ink-500">{e.initial_config.preset} · {e.initial_config.cell}</span></div>
        <p className="text-ink-300">{e.task}</p>
        <div className="text-xs text-ink-500">
          事後標註目標：<span className="text-ink-300">{e.hindsight_goal || '（尚未標註）'}</span>
        </div>
        <div className="flex gap-1.5">
          <input className={inputCls} placeholder="實際達成了什麼？（hindsight relabeling）" value={goal} onChange={(ev) => setGoal(ev.target.value)} />
          <Btn small onClick={() => relabel.mutate()} disabled={!goal}>標註</Btn>
        </div>
        <div className="flex flex-wrap items-center gap-1.5 pt-1">
          <Btn small onClick={() => replay.mutate()} disabled={replay.isPending || e.status === 'open'}>
            {replay.isPending ? '重播中…' : '重播並比對'}</Btn>
          <Btn small tone="quiet" onClick={() => split.mutate(e.split === 'test' ? 'train' : 'test')}>
            {e.split === 'test' ? '移回訓練集' : '設為測試集（不進訓練）'}</Btn>
          <span className="text-xs text-ink-500">引擎 {String(e.versions.engine ?? '?')}</span>
        </div>
        <ErrorLine error={replay.error} />
        {replay.data && (
          <div className={`rounded border px-2 py-1.5 text-xs ${replay.data.reproduced ? 'border-diff/40 text-diff' : 'border-poly/40 text-poly'}`}>
            {replay.data.reproduced ? '每一步的 status 與 objective 都重現了。' : '有步驟沒有重現：'}
            {replay.data.steps.filter((s: any) => !s.match).map((s: any) => (
              <div key={s.seq} className="font-mono">#{s.seq} {s.action}: {JSON.stringify(s.original)} → {JSON.stringify(s.replayed)}</div>
            ))}
            <div className="text-ink-500">重播存成 {replay.data.replay_episode}（不進訓練資料）</div>
          </div>
        )}
      </div>
      <div className="min-h-0 flex-1 overflow-auto scroll-thin">
        <Timeline events={e.events ?? []} />
      </div>
    </Panel>
  )
}
