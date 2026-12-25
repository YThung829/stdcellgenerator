import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api } from '../../platform/api'
import { Btn, ChoiceCard, H2, Notice, Term } from '../kit'
import { ChangeWarning, StationFrame } from '../StationFrame'
import { useStore } from '../journey'
import { PROCESS, processName } from '../process'

export function S2Process() {
  const { journey, choose } = useStore()
  const meta = useQuery({ queryKey: ['meta'], queryFn: api.meta })
  const presets = meta.data?.presets ?? Object.keys(PROCESS)
  // Known processes in our order (easiest first), unknown ones at the end.
  const ordered = [...Object.keys(PROCESS).filter((p) => presets.includes(p)), ...presets.filter((p) => !PROCESS[p])]
  const main = ordered.filter((p) => PROCESS[p]?.level === 'main')
  const hard = ordered.filter((p) => PROCESS[p]?.level !== 'main')
  const [more, setMore] = useState(!!journey.preset && hard.includes(journey.preset))

  // Built-in cells come from the process's own library: check the cell is there.
  const check = useQuery({
    queryKey: ['cells', journey.preset, journey.netlistId ?? ''],
    queryFn: () => api.cells(journey.preset!, journey.netlistId),
    enabled: !!journey.preset && journey.source === 'sample',
  })
  const missingCell = journey.source === 'sample' && check.data && !check.data.cells.some((c) => c.cell === journey.cell)

  const card = (p: string) => (
    <ChoiceCard key={p} icon="layers" selected={journey.preset === p} onClick={() => choose(2, { preset: p })}
      tag={p === 'FinFET_4T_SH' ? '第一次建議' : undefined}
      title={PROCESS[p]?.name ?? p}
      line={<>{PROCESS[p]?.line ?? '其他製程。'} <span className="block t-small text-soft">代號：{p}</span></>} />
  )

  return (
    <StationFrame n={2} needs={[1]}
      todo="點一張製程卡。"
      look="每張卡的一句話說明。不確定就選「FinFET 標準款」。"
      where="這一站不產生檔案。你的選擇會記住，下一站會用到。"
      lookTarget="process-cards"
      hint="點一張製程卡。"
      doneText={journey.preset ? `你選了「${processName(journey.preset)}」。` : undefined}>
      <ChangeWarning />
      <section id="process-cards" className="g-stack">
        <H2 icon="layers">常用的<Term k="process">製程</Term></H2>
        <div className="grid gap-4 lg:grid-cols-3">{main.map(card)}</div>

        <div>
          <Btn icon={more ? 'x' : 'list'} onClick={() => setMore((m) => !m)} pressed={more}>
            {more ? '收起比較難的製程' : `顯示更多製程（${hard.length} 種，比較難）`}
          </Btn>
        </div>
        {more && (
          <>
            <p className="t-body text-soft">這些製程故意拿掉一些<Term k="track">軌道</Term>，用來挑戰 AI。</p>
            <div className="grid gap-4 lg:grid-cols-3">{hard.map(card)}</div>
          </>
        )}
      </section>
      {missingCell && (
        <Notice tone="warn" title={`這個製程沒有 ${journey.cell}。`}>
          <p>請換一張製程卡，或回第 1 站換一顆 cell。</p>
        </Notice>
      )}
    </StationFrame>
  )
}
