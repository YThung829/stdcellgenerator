import { useState, type ReactNode } from 'react'
import { imageUrl, type Episode } from '../../platform/api'
import { API_ROOT, BASE, dataOf, downloadBlob, downloadText, downloadUrl, folderOf, useSoft } from '../gapi'
import { Icon, type IconName } from '../icons'
import { Btn, CopyBtn, ErrorBox, H2, Notice, PathLine, Term, VerdictBadge, Waiting } from '../kit'
import { stationHref } from '../route'
import { StationFrame } from '../StationFrame'
import { useStore, type FileInfo } from '../journey'
import { zip } from '../zip'
import { processName } from '../process'
import { bestOf, num, threeChecks, useEpisode, type Best } from './result'
import { fmtNum } from '../format'

/** How each file kind is introduced to the reader. */
const KINDS: Record<string, { name: string; term?: string; icon: IconName; line: string; order: number }> = {
  png: { name: '版面圖（PNG）', icon: 'grid', line: '一張圖，看得到電晶體和走線。', order: 1 },
  layout: { name: '版面 JSON', term: 'layoutJson', icon: 'code', line: '完整的排版資料，程式可以讀。', order: 2 },
  gds: { name: 'GDS', term: 'gds', icon: 'layers', line: '工廠讀的版面檔。', order: 4 },
  lef: { name: 'LEF', term: 'lef', icon: 'layers', line: '給擺放工具看的外框和接腳。', order: 5 },
  res: { name: '引擎結果（.res）', icon: 'file', line: '排版引擎的原始輸出。給工程師看。', order: 6 },
  var: { name: '求解變數（.var）', icon: 'file', line: '求解器每個變數的值。檔案比較大。', order: 7 },
  log: { name: '求解紀錄（.log）', icon: 'file', line: '求解過程的文字紀錄。出問題時給工程師看。', order: 8 },
}
const abs = (url: string) => (url.startsWith('http') ? url : API_ROOT + url)
const size = (b?: number) => (b == null ? '' : b < 1024 ? `${b} B` : b < 1048576 ? `${Math.round(b / 1024)} KB` : `${(b / 1048576).toFixed(1)} MB`)

const esc = (t: unknown) => String(t ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
const bytesOf = async (url: string) => {
  const r = await fetch(url)
  if (!r.ok) throw new Error(`下載失敗（${r.status}）`)
  return new Uint8Array(await r.arrayBuffer())
}
function dataUrl(b: Uint8Array, mime: string): string {
  let s = ''
  for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode(...b.subarray(i, i + 0x8000))
  return `data:${mime};base64,${btoa(s)}`
}

/** One page that opens in any browser: big type, the picture inside, nothing to install. */
function report(ep: Episode, best: Best, runDir: string | null, files: FileInfo[], picture: string | null): string {
  const c = ep.initial_config
  const m = best.metrics as Record<string, unknown>
  const word = { pass: '✓ 通過', fail: '✗ 沒通過', none: '－ 沒有檢查', wait: '… 等待中' }
  const name = { solver: '求解', structure: '結構', lvs: '邏輯 LVS' }
  const row = (a: string, b: string) => `<tr><th>${esc(a)}</th><td>${esc(b)}</td></tr>`
  return `<!doctype html><html lang="zh-Hant-TW"><meta charset="utf-8"><title>排版報告：${esc(c.cell)}</title>
<style>body{font:19px/1.7 "Atkinson Hyperlegible","Noto Sans TC","Microsoft JhengHei",sans-serif;letter-spacing:.02em;background:#faf6ee;color:#2f2b26;max-width:900px;margin:32px auto;padding:0 24px}
h1{font-size:34px}h2{font-size:26px;margin-top:36px}table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:10px 16px 10px 0;border-bottom:2px solid #ebe3d4;vertical-align:top}th{white-space:nowrap}img{max-width:100%;background:#fff;border:2px solid #d9cfbd;border-radius:16px}td{word-break:break-all}</style>
<h1>排版報告：${esc(c.cell)}</h1>
<table>${row('製程', `${processName(c.preset)}（${c.preset}）`)}${row('電路來源', c.netlist_id ? `上傳的電路檔 ${c.netlist_id}` : '內建元件庫')}${row('工作紀錄', ep.id)}${row('客戶設計', ep.confidential ? '是（不外流）' : '否')}${row('產生時間', new Date().toLocaleString('zh-TW'))}</table>
<h2>三個檢查</h2><table>${threeChecks(best).map((k) => row(name[k.key], `${word[k.verdict]}。${k.why}`)).join('')}${best.verifier?.checks?.drc?.pass == null ? row('DRC（工廠規則）', '－ 沒有檢查。系統還沒接上這個檢查。送工廠前，要另外做。') : ''}</table>
<h2>數字（越小越好）</h2><table>${row('面積（cell 寬度）', fmtNum(num(m, 'cell_width')))}${row('線長', fmtNum(num(m, 'wirelength')))}${row('通孔', fmtNum(num(m, 'via_count')))}${row('分數', fmtNum(best.objective))}${row('求解時間', `${fmtNum(num(m, 'solve_seconds'), 1)} 秒`)}</table>
${picture ? `<h2>版面圖</h2><img alt="${esc(c.cell)} 的版面圖" src="${picture}">` : ''}
<h2>檔案位置</h2><table>${row('資料夾', runDir ?? '（沒有）')}${files.map((f) => row(KINDS[f.kind]?.name ?? f.kind, f.path ?? abs(f.url))).join('')}</table></html>`
}

function FileRow({ icon, name, term, line, children, missing }: {
  icon: IconName; name: string; term?: string; line: string; children?: ReactNode; missing?: boolean
}) {
  return (
    <li className="flex flex-wrap items-center gap-4 border-b-2 border-line-soft py-4 last:border-b-0">
      <span className={`rounded-xl p-2.5 ${missing ? 'bg-line-soft text-soft' : 'bg-ok-tint text-ok'}`}><Icon name={icon} size={28} /></span>
      <div className="min-w-[14rem] flex-1">
        <p className="t-lead font-bold">{term ? <Term k={term}>{name}</Term> : name}</p>
        <p className="t-body text-soft">{line}</p>
      </div>
      <div className="flex flex-wrap items-center gap-3">{children}</div>
    </li>
  )
}

export function S5Files() {
  const { journey, update } = useStore()
  const ep = useEpisode(journey.episodeId)
  const best = bestOf(ep.data)
  const listed = useSoft<{ files: FileInfo[] }>(['files', journey.episodeId, best?.event_id], journey.episodeId ? `/episodes/${journey.episodeId}/files` : null)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState<string | null>(null)

  // The API's list is the truth; until that endpoint answers, build the list from the result's artifacts.
  const fromApi = dataOf(listed.data)?.files
  const files: FileInfo[] = fromApi ?? (best ? [
    { kind: 'png', name: 'layout.png', url: imageUrl(best.event_id).replace(API_ROOT, ''), path: best.artifacts?.png },
    { kind: 'layout', name: 'layout.json', url: `${BASE.replace(API_ROOT, '')}/events/${best.event_id}/layout` },
    ...Object.entries(best.artifacts ?? {}).filter(([k]) => ['res', 'var', 'log', 'gds', 'lef'].includes(k))
      .map(([k, v]) => ({ kind: k, name: String(v).split(/[\\/]/).pop() ?? k, url: '', path: String(v) })),
  ] : [])
  const byKind = (k: string) => files.find((f) => f.kind === k)
  const log = byKind('log')?.path, png = byKind('png')?.path
  const runDir = log ? folderOf(log) : folderOf(folderOf(png))
  const cell = ep.data?.initial_config.cell ?? 'cell'
  const stem = `${cell}_${ep.data?.initial_config.preset ?? ''}`
  const [how, setHow] = useState<'file' | 'path' | null>(null)
  const got = () => { setHow('file'); update({ got5: true }) }
  const gotPath = () => { setHow((h) => h ?? 'path'); update({ got5: true }) }

  const run = async (key: string, fn: () => Promise<void> | void) => {
    setError(null); setBusy(key)
    try { await fn(); got() } catch (e) { setError(e) } finally { setBusy(null) }
  }
  const nameFor = (f: FileInfo) => (f.kind === 'png' ? `${stem}.png` : f.kind === 'layout' ? `${stem}_layout.json` : f.name)
  const dl = (f: FileInfo) => run(f.kind, () => downloadUrl(abs(f.url), nameFor(f)))
  const makeReport = async () => {
    const f = byKind('png')
    const img = f?.url ? await bytesOf(abs(f.url)).catch(() => null) : null
    return report(ep.data!, best!, runDir, files, img && dataUrl(img, 'image/png'))
  }
  const dlReport = () => run('report', async () => downloadText(await makeReport(), `${stem}_report.html`, 'text/html;charset=utf-8'))
  // Everything in one .zip: one download, so the browser has nothing to ask.
  const zipped = files.filter((f) => f.url)
  const dlAll = () => run('all', async () => {
    const parts = await Promise.all(zipped.map(async (f) => ({ name: nameFor(f), data: await bytesOf(abs(f.url)) })))
    parts.push({ name: `${stem}_report.html`, data: new TextEncoder().encode(await makeReport()) })
    downloadBlob(zip(parts), `${stem}.zip`)
  })

  const main = ['png', 'layout']
  const missingMain = ['gds', 'lef'].filter((k) => !byKind(k))
  const extra = files.filter((f) => !main.includes(f.kind)).sort((a, b) => (KINDS[a.kind]?.order ?? 9) - (KINDS[b.kind]?.order ?? 9))

  return (
    <StationFrame n={5} needs={[3]}
      todo="按「全部下載」。或一個一個下載。"
      look="每個檔案旁邊都有一句說明。灰色代表這次沒有產生。"
      where={runDir ? '下載的檔案在「下載」資料夾。原始檔案的位置寫在這一頁最下面。' : '下載的檔案會在你電腦的「下載」資料夾。'}
      lookTarget="file-list"
      doneText={how === 'file' ? '檔案在「下載」資料夾。' : how === 'path' ? '路徑複製好了。' : '這一站做完了。'}
      hint="按「全部下載」。"
      action={best && (
        <Btn tone="primary" size="lg" icon="download" onClick={dlAll} disabled={!!busy}>{busy === 'all' ? '下載中…' : '全部下載'}</Btn>
      )}>

      {ep.isLoading ? <Waiting>正在讀取檔案清單…</Waiting>
        : ep.error ? <ErrorBox error={ep.error} onRetry={() => ep.refetch()} />
        : !best ? (
          <Notice tone="warn" title="這筆紀錄還沒有結果，所以沒有檔案。" action={<Btn tone="primary" icon="left" href={stationHref(3)}>回第 3 站</Btn>}>
            <p>回第 3 站，再排一次。</p>
          </Notice>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-4">
              {journey.got5 && <Btn icon="download" onClick={dlAll} disabled={!!busy}>{busy === 'all' ? '下載中…' : '全部下載'}</Btn>}
              <p className="t-body text-soft">「全部下載」會給你一個 .zip 壓縮檔，裡面有 {zipped.length + 1} 個檔案。</p>
            </div>
            <ErrorBox error={error} onRetry={dlAll} retryLabel="再下載一次" retryIcon="download" />

            <section id="file-list" className="rounded-3xl border-2 border-line bg-card p-5">
              <H2 icon="file">檔案清單</H2>
              <ul className="mt-2">
                {main.map((k) => {
                  const f = byKind(k), meta = KINDS[k]
                  return (
                    <FileRow key={k} icon={meta.icon} name={meta.name} term={meta.term} missing={!f} line={f ? `${meta.line} ${size(f.bytes)}` : '這次沒有這個檔案。'}>
                      {f?.url ? <Btn icon="download" onClick={() => dl(f)} disabled={!!busy}>{busy === k ? '下載中…' : '下載'}</Btn> : <VerdictBadge v="none" word="這次沒有" />}
                    </FileRow>
                  )
                })}
                <FileRow icon="file" name="報告" term="report" line="一頁摘要，有圖有數字。用瀏覽器就能打開。">
                  <Btn icon="download" onClick={dlReport} disabled={!!busy}>下載報告</Btn>
                </FileRow>
                {missingMain.map((k) => (
                  <FileRow key={k} icon={KINDS[k].icon} name={KINDS[k].name} term={KINDS[k].term} missing
                    line={`這一顆還沒有 ${KINDS[k].name} 檔。系統目前還不會輸出 ${KINDS[k].name}。`}>
                    <VerdictBadge v="none" word="這次沒有" />
                  </FileRow>
                ))}
                {extra.map((f) => {
                  const meta = KINDS[f.kind] ?? { name: f.kind, icon: 'file' as IconName, line: '其他檔案。' }
                  return (
                    <FileRow key={f.kind} icon={meta.icon} name={meta.name} term={meta.term} line={`${meta.line} ${size(f.bytes)}`}>
                      {f.url && <Btn icon="download" onClick={() => dl(f)} disabled={!!busy}>{busy === f.kind ? '下載中…' : '下載'}</Btn>}
                      {f.path && <CopyBtn text={f.path} label="複製路徑" onCopy={gotPath} />}
                    </FileRow>
                  )
                })}
              </ul>
            </section>

            {runDir && (
              <section id="folder" className="rounded-3xl border-2 border-line bg-card p-5">
                <H2 icon="folder">在硬碟上的位置</H2>
                <p className="mt-2 t-body">這次排版的所有原始檔案，都在這個資料夾。複製後，貼到檔案總管的網址列就能打開。</p>
                <div className="mt-3"><PathLine path={runDir} label="複製資料夾路徑" onCopy={gotPath} /></div>
              </section>
            )}
          </>
        )}
    </StationFrame>
  )
}
