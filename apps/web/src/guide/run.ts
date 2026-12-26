/**
 * Station 3's live run, kept outside React so it survives leaving the page.
 *
 * Preferred path: AG-UI (POST /agui, SSE). Until that endpoint exists the
 * same two buttons fall back to plain REST: "一鍵求解" = open an episode and
 * act solve_full; "AI 幫我做" = start a local agent run and poll it.
 * Every line shown to the reader is plain words, never a raw event.
 */
import { useSyncExternalStore } from 'react'
import { api, get, type Episode, type EventRow } from '../platform/api'
import { applyPatch, runAgui, StreamMissing, uid, type AguiEvent } from './gapi'
import type { IconName } from './icons'
import type { FileInfo } from './journey'

export type LineState = 'run' | 'ok' | 'bad' | 'info'
export interface Line { key: string; icon: IconName; title: string; detail?: string; state: LineState }
export interface RunResult {
  episode_id?: string; outcome?: string; best_objective?: number | null; verified?: boolean
  checks?: Record<string, boolean | null>; files?: FileInfo[]
  /** From the CUSTOM "briefing" events. */
  predictor_version?: number | null; shown_entry_ids?: string[]
}
export interface RunState {
  phase: 'idle' | 'running' | 'done' | 'error' | 'stopped'
  /** 停下來 was pressed; still running until the record is closed. */
  stopping: boolean
  mode: 'agent' | 'solve' | null
  via: 'agui' | 'rest' | null
  lines: Line[]
  aiText: string
  episodeId: string | null
  result: RunResult | null
  error: string | null
  startedAt: number | null
  snapshot: Record<string, unknown>
}
const IDLE: RunState = { phase: 'idle', stopping: false, mode: null, via: null, lines: [], aiText: '', episodeId: null, result: null, error: null, startedAt: null, snapshot: {} }

let state: RunState = IDLE
const subs = new Set<() => void>()
const set = (p: Partial<RunState> | ((s: RunState) => Partial<RunState>)) => {
  state = { ...state, ...(typeof p === 'function' ? p(state) : p) }
  subs.forEach((f) => f())
}
let abort: AbortController | null = null
let agentRunId: string | null = null

export function useRun(): RunState {
  return useSyncExternalStore((f) => { subs.add(f); return () => subs.delete(f) }, () => state)
}
/** What the AI was shown in this run: kept here so that a stopped run can report it too. */
let brief: { ids: string[]; version: number | null } = { ids: [], version: null }
/** Which run is current. A dropped run may still finish; what it reports is then ignored. */
let generation = 0
/** Forget the run: another cell or process was chosen. Stops it first if it is still going. */
export function dropRun() {
  if (state.phase === 'idle') return
  generation++
  if (state.phase === 'running') void stopRun()
  set(IDLE)
}

// ------------------------------------------------------------ plain words
export const TOOL_WORDS: Record<string, string> = {
  load_cell: '載入這顆 cell',
  solve_full: '擺放電晶體並接線（求解）',
  solve_placement_only: '先只擺放電晶體',
  route_with_placement: '照目前的擺放來接線',
  resolve_window: '重新排其中一小段',
  set_hint: '給求解器一個提示',
  fix_instances: '固定幾顆電晶體的位置',
  unfix_instances: '放開固定的電晶體',
  enable_mirror: '允許電晶體左右翻轉',
  enable_dummy_slots: '加空位，讓接線好走一點',
  set_objective_weights: '調整「面積」和「線長」哪個比較重要',
  set_solver_option: '調整求解器的設定',
  relax_rule: '暫時放寬一條規則',
  restore_rule: '把放寬的規則恢復',
  add_block: '加入一個排版積木',
  compose_block: '組合一個新的排版積木',
  remove_block: '拿掉一個排版積木',
  finish: '收尾，結束這次工作',
  query_state: '看一下目前的狀態',
  query_knowledge: '查知識庫',
  run_verifier: '檢查結果',
  predict_effects: '預測哪個調整最有用',
}
const TOOL_ICON: Record<string, IconName> = {
  solve_full: 'play', solve_placement_only: 'play', route_with_placement: 'play', resolve_window: 'play',
  query_knowledge: 'book', predict_effects: 'chart', run_verifier: 'checkCircle', finish: 'flag', query_state: 'eye',
}
export const STATUS_WORDS: Record<string, string> = {
  OPTIMAL: '找到最好的排法', FEASIBLE: '找到可以用的排法', INFEASIBLE: '這樣排不出來',
  UNKNOWN: '時間內沒找到排法', MODEL_INVALID: '設定有問題', QUERY: '查好了', ERROR: '出錯了',
}
export function statusWord(s: string | null | undefined): string {
  return s ? STATUS_WORDS[s.toUpperCase()] ?? s : '—'
}
function stepWord(name: string): string {
  const n = name.toLowerCase()
  const num = n.match(/(\d+)/)?.[1]
  if (/brief/.test(n)) return '先讀系統給的提示'
  if (/verif|check/.test(n)) return '檢查結果'
  if (/solve/.test(n)) return '求解'
  if (/finish|close|wrap/.test(n)) return '收尾'
  if (/turn|round|step|iter/.test(n) && num) return `第 ${num} 步`
  return name
}
function summarize(content: unknown): { text: string; good: boolean | null } {
  let v: unknown = content
  if (typeof v === 'string') { const raw = v; try { v = JSON.parse(raw) } catch { return { text: raw.slice(0, 140), good: null } } }
  const o = (v ?? {}) as Record<string, any>
  const r = (o.result ?? o) as Record<string, any>
  if (r.status) {
    const ok = ['OPTIMAL', 'FEASIBLE'].includes(String(r.status).toUpperCase())
    // A placement without wires is the first half of the work, not a failure.
    if (ok && r.delta?.unrouted) return { text: '先排好了位置，還沒接線。', good: true }
    // Not 「找到最好的排法」 when a check failed: that reads as good news.
    if (ok && (r.verifier?.pass ?? r.verifier_pass) === false && typeof r.objective === 'number') {
      return { text: `這次的分數是 ${Math.round(r.objective).toLocaleString()}，但有檢查沒通過。`, good: true }
    }
    const parts = [statusWord(r.status)]
    if (typeof r.objective === 'number') parts.push(`分數 ${Math.round(r.objective).toLocaleString()}`)
    const pass = r.verifier?.pass ?? r.verifier_pass
    if (pass === true) parts.push('檢查通過')
    return { text: parts.join('，') + '。', good: String(r.status).toUpperCase() === 'QUERY' ? null : ok }
  }
  if (o.error) return { text: /invalid param/i.test(String(o.error)) ? '設定的格式不對，這一步沒有做。會再試別的。' : `沒成功：${String(o.error).slice(0, 120)}`, good: false }
  return { text: '', good: null }
}

// ----------------------------------------------------------------- lines
const push = (l: Line) => set((s) => ({ lines: [...s.lines, l] }))
const patchLine = (key: string, p: Partial<Line>) =>
  set((s) => ({ lines: s.lines.map((l) => (l.key === key ? { ...l, ...p } : l)) }))
const closeRunning = (to: LineState = 'ok') =>
  set((s) => ({ lines: s.lines.map((l) => (l.state === 'run' ? { ...l, state: to } : l)) }))

export interface StartInput {
  mode: 'agent' | 'solve'
  cell: string
  preset: string
  netlistId: string | null
  confidential: boolean
  timeLimit: number
  /** Friendly process name for the first line. */
  presetLabel?: string
  onEpisode: (id: string) => void
  onFinish: (r: RunResult) => void
}

export async function startRun(inp: StartInput) {
  if (state.phase === 'running') return
  abort = new AbortController()
  agentRunId = null
  brief = { ids: [], version: null }
  const mine = ++generation
  const live = () => mine === generation
  const { onEpisode, onFinish } = inp
  inp = { ...inp, onEpisode: (id) => { if (live()) onEpisode(id) }, onFinish: (r) => { if (live()) onFinish(r) } }
  set({ ...IDLE, phase: 'running', mode: inp.mode, startedAt: Date.now() })
  push({ key: 'start', icon: 'play', title: `開始：${inp.cell}，製程「${inp.presetLabel ?? inp.preset}」`, state: 'info' })
  try {
    await viaAgui(inp)
  } catch (e) {
    if (!live()) return
    if ((e as Error).name === 'AbortError') { await settleStopped(inp, live); return }
    // The system is off: say so at once, no detour through the older calls.
    if (e instanceof StreamMissing && e.message !== 'offline') {
      set({ via: 'rest' })
      try {
        if (inp.mode === 'solve') await restSolve(inp)
        else await restAgent(inp)
      } catch (e2) {
        if (!live()) return
        if ((e2 as Error).name === 'AbortError') { await settleStopped(inp, live); return }
        closeRunning('bad')
        set({ phase: 'error', error: (e2 as Error).message ?? String(e2) })
      }
      return
    }
    closeRunning('bad')
    set({ phase: 'error', error: (e as Error).message ?? String(e) })
  }
}

/** The reader pressed 停下來. A layout that was already found still counts, so go and look for one. */
async function settleStopped(inp: StartInput, live: () => boolean) {
  closeRunning('info')
  const read = () => (state.episodeId ? api.episode(state.episodeId).catch(() => null) : Promise.resolve(null))
  let ep = await read()
  // An AI run closes its own record after a stop: wait for that, but not for ever.
  // A one-click run stays open on purpose (station 6 closes it).
  for (let i = 0; inp.mode === 'agent' && ep?.status === 'open' && i < 30 && live(); i++) {
    await new Promise((r) => setTimeout(r, 1500))
    ep = await read()
  }
  if (!live()) return
  const best = ep?.state?.best_result
  if (!ep || !best) { set({ phase: 'stopped', stopping: false }); return }
  const pass = best.verifier?.pass === true
  const out: RunResult = {
    episode_id: ep.id, outcome: pass ? 'success' : 'unverified', verified: pass, best_objective: best.objective ?? null,
    predictor_version: brief.version, shown_entry_ids: brief.ids,
  }
  set({ phase: 'stopped', stopping: false, result: out })
  inp.onFinish(out)
}

export async function stopRun() {
  set({ stopping: true })
  abort?.abort()
  if (agentRunId) { try { await api.stopAgent(agentRunId) } catch { /* already stopped */ } }
}

// ------------------------------------------------------------------ AG-UI
async function viaAgui(inp: StartInput) {
  set({ via: 'agui' })
  const say = inp.mode === 'agent'
    ? `請幫我排 ${inp.cell}，要通過驗證，面積和線長盡量小。`
    : `一鍵求解 ${inp.cell}。`
  // A person pressed 「一鍵求解」, so the record must say "human". AG-UI opens every
  // episode as the local AI, so open it here first and hand it over.
  let episodeId: string | undefined
  if (inp.mode === 'solve') {
    const made = await api.createEpisode({
      task: `一鍵求解 ${inp.cell}`, operator: 'human', confidential: inp.confidential,
      config: { preset: inp.preset, cell: inp.cell, netlist_id: inp.netlistId, time_limit: inp.timeLimit },
    })
    episodeId = made.id
    set({ episodeId }); inp.onEpisode(episodeId)
  }
  let textKey: string | null = null
  let finished = false
  await runAgui({
    threadId: uid('thread'), runId: uid('run'),
    state: { episode_id: episodeId, cell: inp.cell, preset: inp.preset, netlist_id: inp.netlistId ?? undefined, time_limit: inp.timeLimit, confidential: inp.confidential },
    messages: [{ id: uid('msg'), role: 'user', content: say }], tools: [], context: [],
    // Solve mode leaves the episode open: station 6's good/bad closes it through the Action API.
    forwardedProps: inp.mode === 'solve' ? { mode: 'solve', finish: false } : { mode: inp.mode },
  }, (e: AguiEvent) => {
    const t = e.type
    if (t === 'RUN_STARTED') {
      push({ key: 'agui-start', icon: 'checkCircle', title: '系統收到了，開始工作。', state: 'ok' })
    } else if (t === 'STATE_SNAPSHOT') {
      const snap = (e.snapshot ?? {}) as Record<string, unknown>
      set({ snapshot: snap })
      const ep = (snap.episode_id ?? snap.episodeId) as string | undefined
      if (ep && ep !== state.episodeId) { set({ episodeId: ep }); inp.onEpisode(ep) }
    } else if (t === 'STATE_DELTA') {
      const snap = applyPatch(state.snapshot, (e.delta ?? []) as { op: string; path: string; value?: unknown }[])
      set({ snapshot: snap })
      const ep = (snap.episode_id ?? snap.episodeId) as string | undefined
      if (ep && ep !== state.episodeId) { set({ episodeId: ep }); inp.onEpisode(ep) }
    } else if (t === 'STEP_STARTED') {
      const name = String(e.stepName ?? e.step_name ?? '下一步')
      push({ key: `step-${name}-${state.lines.length}`, icon: 'list', title: stepWord(name), state: 'run' })
    } else if (t === 'STEP_FINISHED') {
      const name = String(e.stepName ?? e.step_name ?? '')
      const l = [...state.lines].reverse().find((x) => x.key.startsWith(`step-${name}-`) && x.state === 'run')
      if (l) patchLine(l.key, { state: 'ok' })
    } else if (t === 'TEXT_MESSAGE_START') {
      textKey = String(e.messageId ?? uid('m'))
      set({ aiText: '' })
    } else if (t === 'TEXT_MESSAGE_CONTENT') {
      set((s) => ({ aiText: s.aiText + String(e.delta ?? '') }))
    } else if (t === 'TEXT_MESSAGE_END') {
      const text = state.aiText.trim()
      if (text) push({ key: `say-${textKey}`, icon: 'sparkle', title: 'AI 說：', detail: text, state: 'info' })
      set({ aiText: '' })
    } else if (t === 'TOOL_CALL_START') {
      const name = String(e.toolCallName ?? e.tool_call_name ?? '')
      push({ key: `tool-${e.toolCallId ?? uid('t')}`, icon: TOOL_ICON[name] ?? 'hand', title: TOOL_WORDS[name] ?? name, state: 'run' })
    } else if (t === 'TOOL_CALL_RESULT') {
      const key = `tool-${e.toolCallId}`
      const { text, good } = summarize(e.content)
      if (state.lines.some((l) => l.key === key)) patchLine(key, { state: good === false ? 'bad' : 'ok', detail: text || undefined })
      else if (text) push({ key: uid('r'), icon: 'checkCircle', title: text, state: good === false ? 'bad' : 'ok' })
    } else if (t === 'CUSTOM') {
      const name = String(e.name ?? '')
      if (name === 'briefing') {
        const v = (e.value ?? {}) as { shown_entry_ids?: string[]; predictor_version?: number | null; ranking?: unknown[] }
        const ids = v.shown_entry_ids ?? []
        brief = { ids: [...new Set([...brief.ids, ...ids])], version: v.predictor_version ?? brief.version }
        const parts = [ids.length ? `${ids.length} 條知識庫的建議` : '', v.ranking?.length ? `預測器（第 ${v.predictor_version ?? '?'} 版）排好的 ${v.ranking.length} 個做法` : '']
          .filter(Boolean).join('，和')
        const first = !state.lines.some((l) => l.key.startsWith('brief'))
        push({ key: uid('brief'), icon: 'book', title: `${first ? 'AI 先讀了系統給的提示' : 'AI 再看一次提示'}${parts ? `：${parts}` : ''}。`, state: 'info' })
      } else if (name === 'nudge') {
        push({ key: uid('nudge'), icon: 'help', title: '系統提醒 AI：先別放棄，再試一下。', state: 'info' })
      }
    } else if (t === 'RUN_FINISHED') {
      finished = true
      const raw = (e.result ?? {}) as RunResult
      const ep = raw.episode_id ?? state.episodeId ?? undefined
      const r: RunResult = { ...raw, episode_id: ep, files: Array.isArray(raw.files) ? raw.files : [],
        predictor_version: brief.version, shown_entry_ids: brief.ids }
      closeRunning('ok')
      push({ key: 'finish', icon: 'flag', title: finishWords(r), state: r.verified || r.outcome === 'success' ? 'ok' : 'info' })
      set({ phase: 'done', result: r, episodeId: ep ?? null })
      inp.onFinish(r)
    } else if (t === 'RUN_ERROR') {
      finished = true
      closeRunning('bad')
      set({ phase: 'error', error: String(e.message ?? '執行失敗') })
    }
  }, abort!.signal)
  if (!finished && state.phase === 'running') {
    closeRunning('info')
    set({ phase: 'error', error: '連線中斷了，沒有收到結束訊號。' })
  }
}

function finishWords(r: RunResult): string {
  const score = typeof r.best_objective === 'number' ? `最好的分數是 ${Math.round(r.best_objective).toLocaleString()}。` : ''
  if (r.verified === true || r.outcome === 'success') return `做完了，而且通過檢查。${score}`
  if (typeof r.best_objective === 'number') return `做完了，但檢查還沒全過。${score}`
  return '結束了，這次沒有找到排法。'
}

// ------------------------------------------------------------- REST: solve
async function restSolve(inp: StartInput) {
  push({ key: 'rest-ep', icon: 'file', title: '建立一筆工作紀錄', state: 'run' })
  // viaAgui may have opened it already, before it found the stream missing.
  const ep = state.episodeId ? { id: state.episodeId } : await api.createEpisode({
    task: `一鍵求解 ${inp.cell}`, confidential: inp.confidential,
    config: { preset: inp.preset, cell: inp.cell, netlist_id: inp.netlistId, time_limit: inp.timeLimit },
  })
  patchLine('rest-ep', { state: 'ok', detail: `紀錄編號 ${ep.id}` })
  set({ episodeId: ep.id })
  inp.onEpisode(ep.id)
  if (abort?.signal.aborted) throw Object.assign(new Error('stopped'), { name: 'AbortError' })
  push({ key: 'rest-solve', icon: 'play', title: TOOL_WORDS.solve_full, detail: `最多 ${inp.timeLimit} 秒。`, state: 'run' })
  const res = await api.act(ep.id, 'solve_full', { time_limit: inp.timeLimit })
  const r = res.result
  const ok = !!r && ['OPTIMAL', 'FEASIBLE'].includes(r.status)
  patchLine('rest-solve', { state: ok ? 'ok' : 'bad', detail: summarize(r).text })
  const pass = r?.verifier?.pass === true
  push({ key: 'rest-verify', icon: 'checkCircle', title: pass ? '檢查結果：三個檢查都通過。' : '檢查結果：還沒全部通過。', state: pass ? 'ok' : 'bad' })
  const out: RunResult = { episode_id: ep.id, outcome: pass ? 'success' : ok ? 'unverified' : 'failed', best_objective: r?.objective ?? null }
  push({ key: 'finish', icon: 'flag', title: finishWords(out), state: pass ? 'ok' : 'info' })
  set({ phase: 'done', result: out })
  inp.onFinish(out)
}

// ------------------------------------------------------------- REST: agent
function eventLine(ev: EventRow): Line | null {
  if (ev.kind !== 'action' || !ev.action) return null
  const word = TOOL_WORDS[ev.action] ?? ev.action
  const r = ev.result
  const s = r ? summarize(r) : { text: '', good: null }
  return { key: `ev-${ev.id}`, icon: TOOL_ICON[ev.action] ?? 'hand', title: word, detail: s.text || undefined, state: s.good === false ? 'bad' : 'ok' }
}

async function restAgent(inp: StartInput) {
  const ping = await api.ping().catch(() => null)
  const policy = ping?.reachable && ping.model_available !== false ? 'llm' : 'scripted'
  if (policy === 'scripted') {
    push({ key: 'rest-noai', icon: 'help', title: '本機 AI 模型沒開，改用「腳本策略」代替。', detail: '腳本策略會照預測器的建議，一步一步試。', state: 'info' })
  }
  push({ key: 'rest-agent', icon: 'sparkle', title: policy === 'llm' ? '請本機 AI 開始工作' : '開始腳本策略', state: 'run' })
  const run = await api.startAgent({
    task: `排 ${inp.cell}，要通過驗證，面積和線長盡量小。`, policy, max_steps: 8,
    config: { preset: inp.preset, cell: inp.cell, netlist_id: inp.netlistId, time_limit: inp.timeLimit },
  })
  agentRunId = run.id
  patchLine('rest-agent', { state: 'ok', detail: `紀錄編號 ${run.episode_id}` })
  set({ episodeId: run.episode_id })
  inp.onEpisode(run.episode_id)
  const base = state.lines.length
  let ep: Episode | null = null
  for (;;) {
    await new Promise((r) => setTimeout(r, 1500))
    const [rv, e] = await Promise.all([
      get<{ status: string; error: string }>(`/agent/runs/${run.id}`).catch(() => null),
      api.episode(run.episode_id).catch(() => null),
    ])
    if (e) {
      ep = e
      const evLines = (e.events ?? []).map(eventLine).filter(Boolean) as Line[]
      const lastAi = [...(e.messages ?? [])].reverse().find((m) => m.role === 'assistant' && m.content?.trim())
      const b = e.state?.best_result
      set((s) => ({ snapshot: { best_objective: b?.objective ?? null, verified: b?.verifier?.pass === true },
        lines: [...s.lines.slice(0, base), ...evLines], aiText: lastAi?.content?.trim().slice(0, 400) ?? '' }))
    }
    const status = rv?.status as string | undefined
    if (status && status !== 'running') {
      if (status === 'error' || rv?.error) throw new Error(rv?.error || 'AI 執行失敗')
      break
    }
    if (abort?.signal.aborted) throw Object.assign(new Error('stopped'), { name: 'AbortError' })
  }
  const best = ep?.state?.best_result
  const out: RunResult = {
    episode_id: run.episode_id,
    outcome: ep?.status === 'success' ? 'success' : best?.verifier?.pass ? 'success' : best ? 'unverified' : 'failed',
    best_objective: best?.objective ?? ep?.best_objective ?? null,
  }
  push({ key: 'finish', icon: 'flag', title: finishWords(out), state: out.outcome === 'success' ? 'ok' : 'info' })
  set({ phase: 'done', result: out })
  inp.onFinish(out)
}
