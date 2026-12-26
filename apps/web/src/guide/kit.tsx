/** Building blocks of the guided UI: big buttons, boxes, term popovers, copy, read-aloud. */
import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { GLOSSARY } from './glossary'
import { Icon, type IconName } from './icons'
import { OFFLINE, plainError } from './format'

// ------------------------------------------------------------------ buttons
type Tone = 'primary' | 'secondary' | 'quiet' | 'danger' | 'ok'
const TONES: Record<Tone, string> = {
  primary: 'bg-brand text-white border-brand hover:bg-brand-dark hover:border-brand-dark shadow-[0_2px_0_rgb(0_0_0/0.12)]',
  secondary: 'bg-card text-text border-edge hover:bg-paper hover:border-soft',
  quiet: 'bg-transparent text-text border-transparent hover:bg-line-soft',
  danger: 'bg-card text-bad border-bad/50 hover:bg-bad-tint',
  ok: 'bg-ok text-white border-ok hover:brightness-110',
}

export function Btn({ children, icon, iconRight, tone = 'secondary', size = 'md', onClick, disabled, href, type = 'button',
  className = '', ariaLabel, title, pressed, download, id, expanded, controls }: {
  children: ReactNode; icon?: IconName; iconRight?: IconName; tone?: Tone; size?: 'md' | 'lg' | 'sm'
  onClick?: () => void; disabled?: boolean; href?: string; type?: 'button' | 'submit'; className?: string
  ariaLabel?: string; title?: string; pressed?: boolean; download?: string; id?: string; expanded?: boolean; controls?: string
}) {
  const sz = size === 'lg' ? 'min-h-[64px] px-4 sm:px-7 t-lead gap-3 rounded-2xl'
    : size === 'sm' ? 'min-h-[44px] px-3.5 t-small gap-2 rounded-xl'
    : 'min-h-[52px] px-3 sm:px-5 t-body gap-2.5 rounded-xl'
  const cls = `inline-flex items-center justify-center whitespace-nowrap border-2 font-bold no-underline transition-colors
    disabled:cursor-not-allowed disabled:opacity-45 aria-disabled:cursor-not-allowed aria-disabled:opacity-45 ${sz} ${TONES[tone]} ${className}`
  const iconSize = size === 'lg' ? 28 : size === 'sm' ? 20 : 24
  const inner = <>{icon && <Icon name={icon} size={iconSize} />}<span>{children}</span>{iconRight && <Icon name={iconRight} size={iconSize} />}</>
  if (href && !disabled) {
    return <a id={id} href={href} className={cls} aria-label={ariaLabel} title={title} download={download}>{inner}</a>
  }
  return (
    <button id={id} type={type} onClick={onClick} disabled={disabled} className={cls} aria-label={ariaLabel} title={title}
      aria-pressed={pressed} aria-expanded={expanded} aria-controls={controls}>
      {inner}
    </button>
  )
}

// ---------------------------------------------------------- choice cards
export function ChoiceCard({ selected, onClick, icon, title, line, tag, children, disabled }: {
  selected: boolean; onClick: () => void; icon?: IconName; title: ReactNode; line?: ReactNode; tag?: string
  children?: ReactNode; disabled?: boolean
}) {
  return (
    <button type="button" onClick={onClick} aria-pressed={selected} disabled={disabled}
      className={`relative flex w-full flex-col items-start gap-2 rounded-2xl border-2 p-5 text-left transition-colors
        disabled:cursor-not-allowed disabled:opacity-70
        ${selected ? 'border-brand bg-brand-tint shadow-[inset_0_0_0_2px_var(--color-brand)]' : 'border-edge bg-card hover:border-soft hover:bg-paper'}`}>
      <span className="flex w-full items-start gap-3">
        {icon && <span className={`mt-0.5 rounded-xl p-2 ${selected ? 'bg-brand text-white' : 'bg-line-soft text-text'}`}><Icon name={icon} size={26} /></span>}
        <span className="min-w-0 flex-1">
          {(tag || selected) && (
            <span className="mb-1 flex flex-wrap gap-2">
              {selected && <span className="inline-flex items-center gap-1 rounded-full bg-brand px-3 py-0.5 t-small font-bold text-white"><Icon name="check" size={18} />已選</span>}
              {tag && <span className="inline-block rounded-full border-2 border-ok/40 bg-ok-tint px-3 py-0.5 t-small font-bold text-ok">{tag}</span>}
            </span>
          )}
          <span className="block t-lead font-bold text-text">{title}</span>
          {line && <span className="mt-1 block t-body text-soft">{line}</span>}
        </span>
      </span>
      {children}
    </button>
  )
}

// ------------------------------------------------------------------ status
export type Verdict = 'pass' | 'fail' | 'none' | 'wait'
const VERDICT: Record<Verdict, { icon: IconName; word: string; cls: string }> = {
  pass: { icon: 'checkCircle', word: '通過', cls: 'bg-ok-tint text-ok border-ok/40' },
  fail: { icon: 'xCircle', word: '沒通過', cls: 'bg-bad-tint text-bad border-bad/40' },
  none: { icon: 'minusCircle', word: '沒有檢查', cls: 'bg-line-soft text-soft border-line' },
  wait: { icon: 'clock', word: '等待中', cls: 'bg-warn-tint text-warn border-warn/40' },
}
export function VerdictBadge({ v, word, big }: { v: Verdict; word?: string; big?: boolean }) {
  const s = VERDICT[v]
  return (
    <span className={`inline-flex items-center gap-2 rounded-full border-2 font-bold ${big ? 'px-4 py-1.5 t-lead' : 'px-3 py-0.5 t-body'} ${s.cls}`}>
      <Icon name={s.icon} size={big ? 28 : 22} />{word ?? s.word}
    </span>
  )
}

// ----------------------------------------------------------------- notices
type NoticeTone = 'error' | 'info' | 'warn' | 'ok' | 'wait'
const NOTICE: Record<NoticeTone, { icon: IconName; cls: string }> = {
  error: { icon: 'alert', cls: 'border-bad/50 bg-bad-tint' },
  warn: { icon: 'alert', cls: 'border-warn/40 bg-warn-tint' },
  info: { icon: 'help', cls: 'border-info/40 bg-info-tint' },
  ok: { icon: 'checkCircle', cls: 'border-ok/40 bg-ok-tint' },
  wait: { icon: 'clock', cls: 'border-line bg-card' },
}
export function Notice({ tone = 'info', title, children, action }: {
  tone?: NoticeTone; title: ReactNode; children?: ReactNode; action?: ReactNode
}) {
  const s = NOTICE[tone]
  return (
    <div role={tone === 'error' ? 'alert' : 'status'} className={`flex items-start gap-4 rounded-2xl border-2 p-5 ${s.cls}`}>
      <Icon name={s.icon} size={30} className={tone === 'error' ? 'text-bad' : tone === 'ok' ? 'text-ok' : tone === 'warn' ? 'text-warn' : 'text-info'} />
      <div className="min-w-0 flex-1 g-stack !gap-2">
        <p className="t-lead font-bold">{title}</p>
        {children && <div className="t-body text-text">{children}</div>}
        {action && <div className="flex flex-wrap gap-3 pt-1">{action}</div>}
      </div>
    </div>
  )
}

/** Nothing to show. Says why: the system is off (`state` offline), or this part is not there yet. */
export function NotReady({ what, state, onRetry, children }: { what: string; state?: string; onRetry?: () => void; children?: ReactNode }) {
  if (state === 'offline') return <ErrorBox error={OFFLINE} onRetry={onRetry} />
  return (
    <Notice tone="wait" title={`${what}還沒準備好`}>
      <p>這個功能正在建置中。現在先看別的地方，晚一點再回來。</p>
      {children}
    </Notice>
  )
}

export function ErrorBox({ error, onRetry, retryLabel = '再試一次', retryIcon = 'refresh', extra }: {
  error: unknown; onRetry?: () => void
  /** Name the button after what it really does, e.g. 「選別的檔案」. */
  retryLabel?: string; retryIcon?: IconName
  /** Another way on, next to the retry button. */
  extra?: ReactNode
}) {
  if (!error) return null
  const { title, next, copy, copyLabel } = plainError(error)
  return (
    <Notice tone="error" title={title} action={(onRetry || extra) && <>{onRetry && <Btn icon={retryIcon} onClick={onRetry}>{retryLabel}</Btn>}{extra}</>}>
      <p>{next}</p>
      {copy && <div className="mt-2"><CodeBlock code={copy} label={copyLabel} wrap /></div>}
    </Notice>
  )
}

// --------------------------------------------------------- 這是什麼？
/**
 * A term with a small help button that opens a short explanation.
 * The first one on a page says 「這是什麼？」 in full; the rest are a round 「?」,
 * so they do not compete with the content. The note is a native popover: it
 * sits in the top layer, so a scrolling table can never clip it.
 */
export function Term({ k, children, bare }: { k: string; children?: ReactNode; bare?: boolean }) {
  const g = GLOSSARY[k]
  const [open, setOpen] = useState(false)
  const [full, setFull] = useState(false)
  const id = useId()
  const btn = useRef<HTMLButtonElement>(null)
  const note = useRef<HTMLSpanElement>(null)
  useLayoutEffect(() => {
    const page = btn.current?.closest('main') ?? document
    setFull(page.querySelector('[data-term]') === btn.current)
  }, [])
  useLayoutEffect(() => {
    if (!open) return
    const el = note.current, b = btn.current
    if (!el || !b) return
    if (!el.matches(':popover-open')) el.showPopover?.()
    const place = () => {
      const r = b.getBoundingClientRect(), w = el.offsetWidth, h = el.offsetHeight
      const below = r.bottom + 8
      el.style.left = `${Math.max(12, Math.min(r.left, window.innerWidth - w - 12))}px`
      el.style.top = `${below + h < window.innerHeight - 12 ? below : Math.max(12, r.top - h - 8)}px`
    }
    place()
    const close = (focus: boolean) => { setOpen(false); if (focus) b.focus() }
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); close(true) } }
    const onDown = (e: MouseEvent) => { if (!el.contains(e.target as Node) && !b.contains(e.target as Node)) close(false) }
    document.addEventListener('keydown', onKey)
    document.addEventListener('mousedown', onDown)
    window.addEventListener('scroll', place, true)
    window.addEventListener('resize', place)
    return () => {
      document.removeEventListener('keydown', onKey)
      document.removeEventListener('mousedown', onDown)
      window.removeEventListener('scroll', place, true)
      window.removeEventListener('resize', place)
    }
  }, [open])
  if (!g) return <>{children}</>
  return (
    <span className="inline">
      {!bare && <span className="underline decoration-dotted decoration-2 underline-offset-4">{children ?? g.term}</span>}
      <button ref={btn} data-term type="button" onClick={(e) => { e.preventDefault(); e.stopPropagation(); setOpen((o) => !o) }}
        aria-expanded={open} aria-controls={id} aria-label={`${g.term}：這是什麼？`} title="這是什麼？"
        className={`ml-1.5 inline-flex min-h-[34px] min-w-[34px] items-center justify-center gap-1 rounded-full border-2 border-info/40 bg-info-tint align-middle t-small font-bold leading-tight tracking-normal text-info hover:border-info ${full ? 'px-2.5' : ''}`}>
        {full ? <><Icon name="help" size={18} />這是什麼？</> : '?'}
      </button>
      {open && (
        <span ref={note} id={id} role="note" popover="manual"
          className="fixed inset-auto m-0 w-[min(26rem,90vw)] whitespace-normal rounded-2xl border-2 border-info/50 bg-card p-4 text-left t-body font-normal text-text shadow-xl">
          <span className="block font-bold">{g.term}</span>
          <span className="mt-1 block">{g.text}</span>
          <button type="button" onClick={(e) => { e.stopPropagation(); setOpen(false); btn.current?.focus() }}
            className="mt-2 inline-flex min-h-[44px] items-center gap-1 rounded-lg px-2 t-small font-bold text-info hover:bg-info-tint">
            <Icon name="x" size={18} />關掉
          </button>
        </span>
      )}
    </span>
  )
}

// -------------------------------------------------------------------- copy
export function CopyBtn({ text, label = '複製', size = 'sm', onCopy }: { text: string; label?: string; size?: 'sm' | 'md'; onCopy?: () => void }) {
  const [done, setDone] = useState(false)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text)
    } catch {
      const ta = document.createElement('textarea')
      ta.value = text; document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove()
    }
    setDone(true)
    onCopy?.()
    setTimeout(() => setDone(false), 2500)
  }
  return (
    <span className="inline-flex items-center">
      <Btn size={size} icon={done ? 'check' : 'copy'} tone={done ? 'ok' : 'secondary'} onClick={copy}>{done ? '已複製' : label}</Btn>
      <span className="sr-only" aria-live="polite">{done ? '已複製到剪貼簿' : ''}</span>
    </span>
  )
}

export function PathLine({ path, label, onCopy }: { path: string; label?: string; onCopy?: () => void }) {
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-xl border-2 border-line bg-paper p-3">
      <Icon name="folder" className="text-soft" />
      <code className="min-w-0 flex-1 break-all text-[0.9em] text-text">{path}</code>
      <CopyBtn text={path} label={label ?? '複製路徑'} onCopy={onCopy} />
    </div>
  )
}

export function CodeBlock({ code, label = '複製', wrap }: { code: string; label?: string; wrap?: boolean }) {
  // The copy button sits above the code, never on top of it.
  return (
    <div className="g-stack !gap-2">
      <div className="flex justify-end"><CopyBtn text={code} label={label} /></div>
      <pre className={`scroll-thin max-h-96 overflow-auto rounded-2xl border-2 border-line bg-code p-4 t-code text-text ${wrap ? 'whitespace-pre-wrap break-words' : ''}`}>{code}</pre>
    </div>
  )
}

// -------------------------------------------------------------- read aloud
/** A Chinese voice of this computer, Taiwan first. Online voices send the text to their maker, so they are never used. */
function pickVoice(): SpeechSynthesisVoice | null {
  const voices = (window.speechSynthesis?.getVoices() ?? []).filter((v) => v.localService)
  return voices.find((v) => /zh[-_]TW/i.test(v.lang)) ?? voices.find((v) => /zh[-_](HK|Hant)/i.test(v.lang))
    ?? voices.find((v) => /^zh/i.test(v.lang)) ?? null
}

/** Voices load late: wait a little for the first list before saying there is none. */
function voicesReady(): Promise<void> {
  const s = window.speechSynthesis
  if (s.getVoices().length) return Promise.resolve()
  return new Promise((resolve) => {
    const done = () => { clearTimeout(t); s.removeEventListener('voiceschanged', done); resolve() }
    const t = setTimeout(done, 1500)
    s.addEventListener('voiceschanged', done)
  })
}

export function SpeakBtn({ text }: { text: string }) {
  const [speaking, setSpeaking] = useState(false)
  const [problem, setProblem] = useState<'voice' | 'silent' | null>(null)
  /** Which press is current: pressing again, or leaving the page, makes the earlier one stale. */
  const turn = useRef(0)
  const supported = typeof window !== 'undefined' && 'speechSynthesis' in window
  useEffect(() => () => { turn.current++; if (supported) window.speechSynthesis.cancel() }, [supported])
  if (!supported) return null
  const toggle = async () => {
    const s = window.speechSynthesis
    const mine = ++turn.current
    s.cancel()
    setProblem(null)
    if (speaking) { setSpeaking(false); return }
    setSpeaking(true)
    await voicesReady()
    if (mine !== turn.current) return
    const v = pickVoice()
    if (!v) { setSpeaking(false); setProblem('voice'); return }
    const u = new SpeechSynthesisUtterance(text)
    u.voice = v
    u.lang = v.lang
    u.rate = 0.9
    let heard = false
    u.onstart = () => { heard = true }
    // Ended without ever starting: the browser kept silent, so say so instead of nothing.
    const over = () => { if (mine === turn.current) { setSpeaking(false); if (!heard) setProblem('silent') } }
    u.onend = over
    u.onerror = over
    s.speak(u)
  }
  return (
    <div className="flex flex-wrap items-center gap-3">
      <span role="status" className="t-small">
        {problem === 'voice' && <>這台電腦沒有中文語音。<br />到 Windows「設定」→「時間與語言」→「語音」，新增「中文（台灣）」。</>}
        {problem === 'silent' && <>瀏覽器沒有唸出來。<br />請檢查音量，再按一次。</>}
      </span>
      <Btn icon={speaking ? 'stop' : 'speaker'} onClick={toggle} pressed={speaking}>{speaking ? '停止朗讀' : '唸給我聽'}</Btn>
    </div>
  )
}

// ------------------------------------------------------------------ misc
export function H2({ children, icon }: { children: ReactNode; icon?: IconName }) {
  return <h2 className="flex items-center gap-3 t-h2 font-bold text-text">{icon && <Icon name={icon} size={30} className="text-brand" />}{children}</h2>
}

export function Panel({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <section className={`rounded-3xl border-2 border-line bg-card p-6 ${className}`}>{children}</section>
}

export function Waiting({ children }: { children: ReactNode }) {
  return (
    <div role="status" className="flex items-center gap-3 rounded-2xl border-2 border-line bg-card p-5 t-body">
      <Icon name="clock" size={28} className="text-warn" />
      <span>{children}</span>
    </div>
  )
}

