import { useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { api, type CellInfo } from '../../platform/api'
import { Icon } from '../icons'
import { Btn, ChoiceCard, ErrorBox, H2, Panel, Term, Waiting } from '../kit'
import { ChangeWarning, StationFrame } from '../StationFrame'
import { useStore } from '../journey'
import { isOffline, pointAt } from '../format'

const SAMPLES: { cell: string; name: string }[] = [
  { cell: 'INV_X1', name: '反相器' },
  { cell: 'NAND2_X1', name: '兩輸入 NAND 閘' },
  { cell: 'NOR2_X1', name: '兩輸入 NOR 閘' },
  { cell: 'AOI21_X1', name: 'AOI21 組合閘' },
]
const LIST_PRESET = 'FinFET_4T_SH'

/** Every circuit in the file has a transistor line without `nfin=`: the engine stops on those. */
function noFinCount(text: string): boolean {
  const blocks = text.split(/^\s*\.SUBCKT\b/im).slice(1).map((b) => b.split(/^\s*\.ENDS\b/im)[0].split(/\r?\n/).slice(1))
  const lacks = (line: string) => /^\s*[^\s*.+]/.test(line) && line.trim().split(/\s+/).length >= 6 && !/\bnfin\s*=\s*\d/i.test(line)
  return blocks.length > 0 && blocks.every((b) => b.some(lacks))
}

export function S1Circuit() {
  const { journey, choose } = useStore()
  const builtin = useQuery({ queryKey: ['cells', LIST_PRESET, ''], queryFn: () => api.cells(LIST_PRESET) })
  const [confidential, setConfidential] = useState(journey.source === 'upload' ? journey.confidential : true)
  const [lastText, setLastText] = useState<{ text: string; name: string } | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  const upload = useMutation({
    mutationFn: async ({ text, name, conf }: { text: string; name: string; conf: boolean }) => {
      if (!text.trim()) throw new Error('empty file')
      if (text.includes('\0')) throw new Error('not a text file')
      if (noFinCount(text)) throw new Error('no nfin')
      const nl = await api.uploadNetlist(text, name.replace(/\.(cdl|sp|spice|cir|net)$/i, ''), conf)
      const cells = await api.cells(LIST_PRESET, nl.id).catch(() => ({ cells: nl.cells.map((c): CellInfo => ({ cell: c })) }))
      if (cells.cells.length && cells.cells.every((c) => c.transistors === 0)) throw new Error('no transistors')
      return { nl, cells: cells.cells }
    },
    onSuccess: ({ nl, cells }, { name, conf }) => {
      choose(1, {
        source: 'upload', netlistId: nl.id, netlistName: nl.name, fileName: name, confidential: conf,
        cells: cells.map((c) => ({ cell: c.cell, transistors: c.transistors, nets: c.nets })),
        cell: cells.length === 1 ? cells[0].cell : null,
      })
      // The next thing to look at (and maybe a cell to choose) is further down: go there.
      setTimeout(() => pointAt('what-read'), 200)
    },
    onError: () => setTimeout(() => pointAt('upload-error'), 200),
  })

  const onFile = async (f: File | undefined) => {
    if (!f) return
    const text = await f.text()
    setLastText({ text, name: f.name })
    upload.mutate({ text, name: f.name, conf: confidential })
  }
  // Dropped anywhere on this station counts, not only on the dashed box.
  useEffect(() => {
    const drop = (e: DragEvent) => { if (e.dataTransfer?.types.includes('Files')) { e.preventDefault(); void onFile(e.dataTransfer.files[0]) } }
    window.addEventListener('drop', drop)
    return () => window.removeEventListener('drop', drop)
  })
  const setConf = (v: boolean) => {
    setConfidential(v)
    // Already uploaded: save the flag again (same file, same id).
    if (lastText && journey.source === 'upload') upload.mutate({ text: lastText.text, name: lastText.name, conf: v })
  }

  const info = (cell: string) => builtin.data?.cells.find((c) => c.cell === cell)
  const pickSample = (cell: string) => {
    const c = info(cell)
    choose(1, {
      source: 'sample', netlistId: null, netlistName: '內建元件庫', fileName: null, confidential: false,
      cells: [{ cell, transistors: c?.transistors, nets: c?.nets }], cell,
    })
  }
  const chosen = journey.cells.find((c) => c.cell === journey.cell)
  const total = journey.cells.reduce((a, c) => a + (c.transistors ?? 0), 0)

  return (
    <StationFrame n={1}
      todo="點一個範例電路。或上傳你自己的電路檔。"
      look="看下面「讀到了什麼」：有幾個 cell、幾顆電晶體。"
      where={journey.source === 'upload' && journey.netlistId
        ? `電路已存進系統：netlists 資料夾裡的 ${journey.netlistId}.cdl。`
        : '範例電路本來就在系統裡。上傳的檔案會存進系統的 netlists 資料夾。'}
      lookTarget="what-read"
      hint={journey.cells.length > 1 && !journey.cell ? '選一個要排的 cell。' : '點一個範例，或上傳電路檔。'}
      doneText={journey.cell ? `你選了 ${journey.cell}。` : undefined}>

      <ChangeWarning />
      <div className="grid gap-6 xl:grid-cols-2">
        <Panel>
          <H2 icon="chip">方法一：點一個範例</H2>
          <p className="mt-2 t-body text-soft">最快。第一次用，建議點「反相器」。</p>
          <div className="mt-4 grid gap-3">
            {SAMPLES.map((s, i) => {
              const c = info(s.cell)
              return (
                <ChoiceCard key={s.cell} icon="chip" selected={journey.source === 'sample' && journey.cell === s.cell}
                  onClick={() => pickSample(s.cell)} tag={i === 0 ? '第一次建議' : undefined}
                  title={<>{s.name} <span className="font-normal text-soft">（{s.cell}）</span></>}
                  line={c?.transistors ? `${c.transistors} 顆電晶體` : builtin.isLoading ? '讀取中…' : undefined} />
              )
            })}
          </div>
        </Panel>

        <Panel>
          <H2 icon="upload">方法二：上傳你的<Term k="netlist">電路檔</Term></H2>
          <p className="mt-2 t-body text-soft">可以用 .cdl、.sp、.spice 檔。</p>

          <label className="mt-4 flex cursor-pointer items-start gap-4 rounded-2xl border-2 border-edge bg-paper p-4 hover:border-soft">
            <input type="checkbox" checked={confidential} onChange={(e) => setConf(e.target.checked)}
              className="mt-1 h-7 w-7 shrink-0 accent-[var(--color-brand)]" />
            <span>
              <span className="flex items-center gap-2 t-body font-bold"><Icon name="lock" size={22} />這是客戶設計（不外流）</span>
              <span className="block t-small text-soft">勾了以後，只在本機使用。不會給雲端 AI，也不會被匯出。<Term k="confidential" bare /></span>
            </span>
          </label>

          <div className="mt-4 rounded-2xl border-[3px] border-dashed border-line bg-card p-6 text-center">
            <Icon name="file" size={40} className="mx-auto text-soft" />
            <p className="mt-2 t-body">把檔案拖到這裡，或按下面的按鈕。</p>
            <input ref={fileRef} type="file" accept=".cdl,.sp,.spice,.cir,.net,.txt" className="sr-only" id="netlist-file" tabIndex={-1} aria-hidden="true"
              onChange={(e) => { onFile(e.target.files?.[0]); e.target.value = '' }} />
            <div className="mt-3 flex justify-center">
              <Btn icon="upload" size="lg" onClick={() => fileRef.current?.click()} disabled={upload.isPending}>
                {upload.isPending ? '上傳中…' : '選擇電路檔'}
              </Btn>
            </div>
          </div>
          <div id="upload-error" className="mt-4">
            {isOffline(upload.error) && lastText
              ? <ErrorBox error={upload.error} onRetry={() => upload.mutate({ text: lastText.text, name: lastText.name, conf: confidential })} />
              : <ErrorBox error={upload.error} onRetry={() => fileRef.current?.click()} retryLabel="選別的檔案" retryIcon="upload" />}
          </div>
        </Panel>
      </div>

      <section id="what-read" className="rounded-3xl border-2 border-info/40 bg-card p-6">
        <H2 icon="eye">讀到了什麼</H2>
        {upload.isPending ? <div className="mt-4"><Waiting>正在讀你的檔案…</Waiting></div>
          : !journey.cells.length ? (
            <p className="mt-3 t-body text-soft">還沒有。點一個範例，或上傳電路檔，這裡就會顯示。</p>
          ) : (
            <div className="mt-4 g-stack">
              <dl className="grid gap-4 sm:grid-cols-3">
                <div className="rounded-2xl bg-paper p-4">
                  <dt className="t-small text-soft">來源</dt>
                  <dd className="t-lead font-bold">{journey.source === 'upload' ? journey.fileName : '範例（內建元件庫）'}</dd>
                </div>
                <div className="rounded-2xl bg-paper p-4">
                  <dt className="t-small text-soft">幾個 <Term k="cell">cell</Term></dt>
                  <dd className="t-num font-bold">{journey.cells.length}</dd>
                </div>
                <div className="rounded-2xl bg-paper p-4">
                  <dt className="t-small text-soft">幾顆<Term k="transistor">電晶體</Term></dt>
                  <dd className="t-num font-bold">{chosen?.transistors ?? (total || '—')}</dd>
                  {chosen && journey.cells.length > 1 && <dd className="t-small text-soft">（你選的這顆）</dd>}
                </div>
              </dl>
              {journey.source === 'upload' && journey.confidential && (
                <p className="flex items-center gap-2 t-body text-text"><Icon name="lock" size={22} className="text-brand" />這份是客戶設計，只在本機使用。</p>
              )}
              {journey.cells.length > 1 && (
                <div>
                  <p className="t-lead font-bold">這個檔案有 {journey.cells.length} 個 cell。要排哪一個？</p>
                  <div className="mt-3 grid gap-3 md:grid-cols-2">
                    {journey.cells.map((c) => (
                      <ChoiceCard key={c.cell} icon="chip" selected={journey.cell === c.cell}
                        onClick={() => choose(1, { cell: c.cell })} title={c.cell} disabled={c.transistors === 0}
                        line={c.transistors ? `${c.transistors} 顆電晶體` : c.transistors === 0 ? '沒有電晶體，不能排。' : undefined} />
                    ))}
                  </div>
                </div>
              )}
              {journey.cell && <p className="t-lead">要排的 cell：<b>{journey.cell}</b></p>}
            </div>
          )}
      </section>
    </StationFrame>
  )
}
