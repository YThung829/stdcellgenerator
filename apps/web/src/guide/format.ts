/** Small helpers shared by the guided pages (no components here). */

/** Turn an API error into a plain sentence plus what to do. */
export interface PlainError { title: string; next: string; /** Something to paste: a command, or the raw message. */ copy?: string; copyLabel?: string }
/** What an unreachable API is called, everywhere. */
export const OFFLINE = new Error('offline')
/** The API did not answer, or the line to it broke in the middle. */
export const isOffline = (e: unknown) => /Failed to fetch|network ?error|offline|input stream/i.test((e as Error)?.message ?? String(e))
/** The local AI (Ollama) did not answer; the system itself did. */
export const isNoAi = (e: unknown) => /ConnectError|WinError 10061|Connection refused/i.test((e as Error)?.message ?? String(e))

export function plainError(e: unknown): PlainError {
  const msg = (e as Error)?.message ?? String(e)
  if (isNoAi(e)) return { title: '本機 AI 沒有開。', next: '打開 Ollama，再試一次。或改用「一鍵求解」，它不用 AI。' }
  if (/model .*not found/i.test(msg)) {
    return { title: '這台電腦還沒有下載 AI 模型。', next: '打開 PowerShell，貼上這一行，等它下載完。也可以先用「一鍵求解」，它不用 AI。', copy: `ollama pull ${msg.match(/model ['"]?([\w.:/-]+)/i)?.[1] ?? 'qwen3:8b'}`, copyLabel: '複製這一行' }
  }
  if (/^empty file$/.test(msg)) return { title: '這個檔案是空的。', next: '請選另一個有內容的電路檔。' }
  if (/^not a text file$/.test(msg)) return { title: '這不是電路檔。', next: '請選 .cdl、.sp 或 .spice 檔。圖片和壓縮檔不行。' }
  if (/^no transistors$/.test(msg)) return { title: '這個電路裡沒有電晶體。', next: '沒有東西可以排。請選另一個電路檔。' }
  if (/^no nfin$/.test(msg)) return { title: '電路檔少了 nfin。', next: '每一行電晶體，後面都要寫 nfin，例如 nfin=2。可以照範例檔 2-nand2.cdl 的寫法改。' }
  if (isOffline(e)) {
    return { title: '連不上系統。', next: '系統可能沒有打開。打開 PowerShell，到專案資料夾，貼上這一行：', copy: '.\\scripts\\start.ps1', copyLabel: '複製這一行' }
  }
  if (/confidential|機密/i.test(msg)) return { title: '這份是客戶設計，不能交給雲端 AI。', next: '請改用「一鍵求解」或「我自己來」。' }
  if (/SUBCKT/i.test(msg)) return { title: '檔案裡找不到電路。', next: '電路檔裡要有 .SUBCKT 這一行。請檢查檔案，或選另一個檔案。' }
  if (/closed/i.test(msg)) return { title: '這筆工作紀錄已經結束了。', next: '回到第 3 站，再排一次。' }
  if (/timeout|time limit/i.test(msg)) return { title: '時間到了，還沒找到排法。', next: '換一顆小一點的 cell，或換「FinFET 標準款」製程，再試一次。' }
  return { title: '出了一點問題。', next: '請再試一次。如果一直發生，請把這段訊息複製給工程師。', copy: msg.slice(0, 600), copyLabel: '複製訊息' }
}

export function fmtNum(v: unknown, digits = 0): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  return v.toLocaleString('zh-TW', { maximumFractionDigits: digits })
}

/** Scroll calmly to an element; jump there if the browser did not animate (background tab, reduced motion). */
export function bringIntoView(el: HTMLElement, at?: 'start') {
  const quick = window.matchMedia('(prefers-reduced-motion: reduce)').matches || document.documentElement.dataset.motion === 'off'
  // A tall section starts at its top; a short one sits in the middle. Asked again later: it may have grown meanwhile.
  const jump = () => el.scrollIntoView({ behavior: 'auto', block: at ?? (el.offsetHeight > window.innerHeight * 0.5 ? 'start' : 'center') })
  const box = el.closest('main')
  const from = box?.scrollTop ?? 0
  jump()
  if (quick || !box) return
  // Own glide instead of `behavior: 'smooth'`: on a busy computer that one can start seconds late
  // and then adds its distance to whatever happened meanwhile, which throws the reader past the place.
  const to = box.scrollTop
  box.scrollTop = from
  const t0 = performance.now()
  let gliding = true
  const step = (now: number) => {
    if (!gliding) return
    const p = Math.min(1, Math.max(0, now - t0) / 450)
    box.scrollTop = from + (to - from) * (1 - (1 - p) ** 3)
    if (p < 1) requestAnimationFrame(step)
    else gliding = false
  }
  requestAnimationFrame(step)
  setTimeout(() => {
    const late = gliding
    gliding = false
    const top = el.getBoundingClientRect().top
    if (late || top < 0 || top > window.innerHeight * 0.7) jump()
  }, 900)
}

/** Scroll to the thing to look at and frame it (still, no blinking) for a few seconds. */
export function pointAt(id: string, at?: 'start') {
  const el = document.getElementById(id)
  if (!el) return
  bringIntoView(el, at)
  el.classList.add('look-here')
  setTimeout(() => el.classList.remove('look-here'), 6000)
}
