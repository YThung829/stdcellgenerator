/**
 * Small client for the endpoints the guided UI needs on top of src/platform/api.ts.
 *
 * Many of them are being built in parallel. `soft()` turns "this endpoint does
 * not exist yet" into a value the page can show as 還沒準備好, instead of an
 * error the reader cannot act on.
 */
import { useQuery } from '@tanstack/react-query'

export const API_ROOT = (import.meta.env.VITE_API_BASE ?? 'http://localhost:8000') as string
export const BASE = API_ROOT + '/api/platform'

export type Soft<T> =
  | { state: 'ok'; data: T }
  | { state: 'missing'; status: number }   // endpoint not built yet
  | { state: 'offline' }                     // API not reachable at all
  | { state: 'error'; status: number; message: string }

async function readDetail(r: Response): Promise<string> {
  try {
    const j = await r.json()
    return typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail ?? j)
  } catch {
    return r.statusText
  }
}

export async function soft<T>(url: string, init?: RequestInit): Promise<Soft<T>> {
  let r: Response
  try {
    r = await fetch(url.startsWith('http') ? url : BASE + url, init)
  } catch {
    return { state: 'offline' }
  }
  if (r.status === 404 || r.status === 405 || r.status === 501) {
    // A 404 with a real "detail" (e.g. "no such episode") is an answer, not a missing route.
    const detail = await readDetail(r)
    if (r.status === 404 && detail && detail !== 'Not Found') {
      return { state: 'error', status: 404, message: detail }
    }
    return { state: 'missing', status: r.status }
  }
  if (!r.ok) return { state: 'error', status: r.status, message: await readDetail(r) }
  const ct = r.headers.get('content-type') ?? ''
  const data = (ct.includes('json') ? await r.json() : await r.text()) as T
  return { state: 'ok', data }
}

export function useSoft<T>(key: unknown[], url: string | null, refetchInterval: number | false = false) {
  return useQuery({
    queryKey: ['soft', ...key],
    queryFn: () => soft<T>(url!),
    enabled: !!url,
    refetchInterval,
    retry: false,
  })
}

export const dataOf = <T,>(s: Soft<T> | undefined): T | undefined => (s && s.state === 'ok' ? s.data : undefined)

/** Download any URL (cross-origin too) under a chosen file name. */
export async function downloadUrl(url: string, filename: string): Promise<void> {
  const r = await fetch(url)
  if (!r.ok) throw new Error(`下載失敗（${r.status}）`)
  downloadBlob(await r.blob(), filename)
}

export function downloadBlob(blob: Blob, filename: string) {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(a.href), 5000)
}

export function downloadText(text: string, filename: string, type = 'text/plain;charset=utf-8') {
  downloadBlob(new Blob([text], { type }), filename)
}

// ------------------------------------------------------------------- AG-UI
export interface AguiEvent {
  type: string
  [k: string]: unknown
}

export interface AguiInput {
  threadId: string
  runId: string
  state: Record<string, unknown>
  messages: { id?: string; role: 'user'; content: string }[]
  tools: unknown[]
  context: unknown[]
  forwardedProps: { mode: 'agent' | 'solve' | 'scripted'; finish?: boolean; max_steps?: number }
}

export class StreamMissing extends Error {}

/**
 * POST the AG-UI run and feed each SSE `data:` JSON to `onEvent`.
 * Throws StreamMissing when the endpoint is not there yet, so the caller can
 * fall back to plain REST.
 */
export async function runAgui(input: AguiInput, onEvent: (e: AguiEvent) => void, signal: AbortSignal) {
  let r: Response
  try {
    r = await fetch(BASE + '/agui', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify(input),
      signal,
    })
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e
    throw new StreamMissing('offline')
  }
  if (r.status === 404 || r.status === 405 || r.status === 501) throw new StreamMissing(String(r.status))
  if (!r.ok || !r.body) throw new Error(await readDetail(r))
  const reader = r.body.getReader()
  const dec = new TextDecoder()
  let buf = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buf += dec.decode(value, { stream: true })
    let cut: number
    // SSE frames end with a blank line.
    while ((cut = buf.search(/\r?\n\r?\n/)) >= 0) {
      const frame = buf.slice(0, cut)
      buf = buf.slice(cut).replace(/^\r?\n\r?\n/, '')
      const data = frame.split(/\r?\n/).filter((l) => l.startsWith('data:')).map((l) => l.slice(5).trimStart()).join('\n')
      if (!data) continue
      try { onEvent(JSON.parse(data)) } catch { /* ignore a malformed frame */ }
    }
  }
}

/** Minimal RFC 6902 (add / replace / remove) for STATE_DELTA. */
export function applyPatch<T>(doc: T, ops: { op: string; path: string; value?: unknown }[]): T {
  const root = structuredClone(doc ?? {}) as Record<string, unknown>
  for (const op of ops ?? []) {
    const parts = op.path.split('/').slice(1).map((p) => p.replace(/~1/g, '/').replace(/~0/g, '~'))
    if (!parts.length) continue
    let cur: Record<string, unknown> | unknown[] = root
    for (const p of parts.slice(0, -1)) {
      const next = (cur as Record<string, unknown>)[p]
      if (next === undefined || next === null || typeof next !== 'object') (cur as Record<string, unknown>)[p] = {}
      cur = (cur as Record<string, unknown>)[p] as Record<string, unknown>
    }
    const last = parts[parts.length - 1]
    if (Array.isArray(cur)) {
      const i = last === '-' ? cur.length : Number(last)
      if (op.op === 'remove') cur.splice(i, 1)
      else if (op.op === 'add') cur.splice(i, 0, op.value)
      else cur[i] = op.value
    } else if (op.op === 'remove') delete cur[last]
    else cur[last] = op.value
  }
  return root as T
}

export function uid(prefix: string) {
  return `${prefix}_${Math.random().toString(36).slice(2, 10)}`
}

/** Folder that holds a file path (Windows or POSIX). */
export function folderOf(path: string | undefined | null): string | null {
  if (!path) return null
  const i = Math.max(path.lastIndexOf('\\'), path.lastIndexOf('/'))
  return i > 0 ? path.slice(0, i) : null
}
