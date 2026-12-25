/** Small helpers shared by the guided pages (no components here). */

/** Turn an API error into a plain sentence plus what to do. */
export interface PlainError { title: string; next: string; /** Something to paste: a command, or the raw message. */ copy?: string; copyLabel?: string }
/** What an unreachable API is called, everywhere. */
export const OFFLINE = new Error('offline')
export function plainError(e: unknown): PlainError {
  const msg = (e as Error)?.message ?? String(e)
  if (/Failed to fetch|NetworkError|offline/i.test(msg)) {
    return { title: '連不上系統。', next: '系統可能沒有打開。打開 PowerShell，到專案資料夾，貼上這一行：', copy: '.\\scripts\\start.ps1', copyLabel: '複製這一行' }
  }
  if (/confidential|機密/i.test(msg)) return { title: '這份是客戶設計，不能交給雲端 AI。', next: '請改用「一鍵求解」或「我自己來」。' }
  if (/SUBCKT/i.test(msg)) return { title: '檔案裡找不到電路。', next: '請確認檔案裡有 .SUBCKT 這一行，再上傳一次。' }
  if (/closed/i.test(msg)) return { title: '這筆工作紀錄已經結束了。', next: '回到第 3 站，再排一次。' }
  if (/timeout|time limit/i.test(msg)) return { title: '時間到了，還沒找到排法。', next: '換一顆小一點的 cell，或換「FinFET 標準款」製程，再試一次。' }
  return { title: '出了一點問題。', next: '請再試一次。如果一直發生，請把這段訊息複製給工程師。', copy: msg.slice(0, 600), copyLabel: '複製訊息' }
}

export function fmtNum(v: unknown, digits = 0): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  return v.toLocaleString('zh-TW', { maximumFractionDigits: digits })
}

/** Scroll calmly to an element; jump there if the browser did not animate (background tab, reduced motion). */
export function bringIntoView(el: HTMLElement) {
  const quick = window.matchMedia('(prefers-reduced-motion: reduce)').matches || document.documentElement.dataset.motion === 'off'
  // A tall section starts at its top; a short one sits in the middle.
  const block = el.offsetHeight > window.innerHeight * 0.6 ? 'start' : 'center'
  el.scrollIntoView({ behavior: quick ? 'auto' : 'smooth', block })
  if (quick) return
  setTimeout(() => {
    const top = el.getBoundingClientRect().top
    if (top < 0 || top > window.innerHeight * 0.7) el.scrollIntoView({ behavior: 'auto', block })
  }, 900)
}

/** Scroll to the thing to look at and frame it (still, no blinking) for a few seconds. */
export function pointAt(id: string) {
  const el = document.getElementById(id)
  if (!el) return
  bringIntoView(el)
  el.classList.add('look-here')
  setTimeout(() => el.classList.remove('look-here'), 6000)
}
