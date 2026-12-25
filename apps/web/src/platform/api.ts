/**
 * Client for /api/platform: the Action API, episodes, both brains, jobs.
 *
 * The UI has no write path of its own: every button that changes a model
 * calls `act()`, the same endpoint the local agent and MCP clients use, with
 * operator "human". That is what makes human work training data.
 */

const BASE = (import.meta.env.VITE_API_BASE ?? 'http://localhost:8000') + '/api/platform'

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) { super(message); this.status = status }
}

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  const r = await fetch(BASE + path, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!r.ok) {
    let msg = r.statusText
    try {
      const j = await r.json()
      msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail)
    } catch { /* not json */ }
    throw new ApiError(r.status, msg)
  }
  const ct = r.headers.get('content-type') ?? ''
  return (ct.includes('json') ? r.json() : r.text()) as Promise<T>
}

export const get = <T,>(p: string) => req<T>('GET', p)
export const post = <T,>(p: string, b: unknown = {}) => req<T>('POST', p, b)
export const put = <T,>(p: string, b: unknown) => req<T>('PUT', p, b)
export const patch = <T,>(p: string, b: unknown) => req<T>('PATCH', p, b)
export const imageUrl = (eventId: number) => `${BASE}/events/${eventId}/image`
export const downloadUrl = (name: string) => `${BASE}/datasets/download/${name}`

export type Operator = 'human' | 'cloud_model' | 'local_model' | 'auto_explore' | 'replay'

export interface ActionMeta {
  name: string; version: number; description: string; readonly: boolean; solves: boolean
  category: string; schema: JsonSchema
}
export interface JsonSchema {
  properties?: Record<string, JsonProp>; required?: string[]; $defs?: Record<string, JsonSchema>
}
export interface JsonProp {
  type?: string; description?: string; default?: unknown; enum?: unknown[]
  anyOf?: JsonProp[]; items?: JsonProp & { $ref?: string }; minimum?: number; maximum?: number
  $ref?: string; const?: unknown
}
export interface Meta {
  actions: ActionMeta[]; operators: Operator[]; presets: string[]
  solver_options: Record<string, string>; versions: Record<string, unknown>
  llm: { base_url: string; model: string }; defaults: { time_limit: number; seed: number }
}

export interface ModelConfig {
  preset: string; cell: string; netlist_id: string | null; time_limit: number; seed: number
  enable_routing: boolean; overrides: Record<string, unknown>; disabled_builtins: string[]
  blocks: { id: string; params: Record<string, unknown> }[]; pinned: Record<string, unknown[]>
}

export interface Verifier {
  pass: boolean
  checks: Record<string, { pass: boolean | null; status?: string; state?: string; reason?: string; violations?: string[] | number }>
  model_gaps: { kind: string; detail: string }[]
}
export interface StepResult {
  status: string; objective: number | null; walltime: number | null
  metrics: Record<string, number | Record<string, number>>
  delta: Record<string, number | boolean | null>; verifier: Verifier; artifacts?: Record<string, string>
}
export interface EventRow {
  id: number; seq: number; ts: number; operator: Operator; kind: string
  action: string | null; action_version: number | null; params: Record<string, unknown>
  config_after: ModelConfig | null; note: string; result?: StepResult
}
export interface Message {
  seq: number; role: string; content: string; tool_calls?: { function: { name: string; arguments: string } }[] | null
  name?: string | null; model?: string | null
}
export interface Placement {
  name: string; x: number; y: number; flip: boolean; width: number; height: number
  src_net: string; drn_net: string; gate_net: string; model: string
}
export interface Layout {
  objective: number | null; placement: Placement[]; pins: string[]
  segments: { net: string; a: [number, number, number]; b: [number, number, number] }[]
  tech: Record<string, number | string>; metrics: Record<string, unknown>
  layer_names?: string[]
}
export interface EpisodeState {
  config: ModelConfig; last_result: (StepResult & { seq: number; event_id: number; action: string }) | null
  best_result: (StepResult & { seq: number; event_id: number }) | null
  layout: Layout | null; netlist: Record<string, number>; summary: string
  features: Record<string, number>
}
export interface Episode {
  id: string; created_at: number; closed_at: number | null; operator: Operator; task: string; goal: string
  hindsight_goal: string; status: string; outcome_note: string; split: string; confidential: boolean
  initial_config: ModelConfig; versions: Record<string, unknown>; parent_id: string | null; tags: string[]
  steps?: number; best_objective?: number | null
  events?: EventRow[]; messages?: Message[]; state?: EpisodeState; progress?: string | null
}
export interface AgentRun {
  id: string; episode_id: string; model: string; status: string; steps: number; error: string
  started_at: number; finished_at: number | null; log: string[]
}
export interface Job {
  id: string; kind: string; total: number; done: number; status: string; episodes: string[]
  error: string; log: string[]; started_at: number; finished_at: number | null
  summary: Record<string, unknown>
}
export interface PlaybookEntry {
  id: string; kind: 'action' | 'insight'; condition: string; condition_text: string[]; action: string | null; advice: string
  helpful: number; harmful: number; neutral: number; success_rate: number | null; status: string
  evidence: { episode: string; seq: number | null; verdict: string; source?: string }[]; lint_note: string; source: string
  applies_to: Record<string, string>; updated_at: number
  fired?: number; correct?: number; precision_lb?: number | null; verified?: boolean
}
export interface CellInfo { cell: string; transistors?: number; nets?: number; pins?: number }

export const api = {
  meta: () => get<Meta>('/meta'),
  stats: () => get<Record<string, any>>('/stats'),
  cells: (preset: string, netlistId?: string | null) =>
    get<{ cells: CellInfo[] }>(`/cells?preset=${encodeURIComponent(preset)}${netlistId ? `&netlist_id=${netlistId}` : ''}`),
  netlists: () => get<{ netlists: { id: string; name: string; cells: string[]; confidential: boolean }[] }>('/netlists'),
  uploadNetlist: (text: string, name: string, confidential: boolean) =>
    post<{ id: string; name: string; cells: string[] }>('/netlists', { text, name, confidential }),
  episodes: (q = '') => get<{ episodes: Episode[] }>(`/episodes${q}`),
  episode: (id: string) => get<Episode>(`/episodes/${id}`),
  createEpisode: (b: { task: string; config: Partial<ModelConfig>; operator?: Operator; split?: string; confidential?: boolean }) =>
    post<Episode>('/episodes', b),
  act: (id: string, action: string, params: Record<string, unknown>, note = '') =>
    post<{ event_id: number; result?: StepResult; response?: unknown }>(`/episodes/${id}/actions`,
      { action, params, operator: 'human', note }),
  override: (id: string, rejected: unknown, chosen: unknown, note: string) =>
    post(`/episodes/${id}/override`, { rejected, chosen, note }),
  close: (id: string, outcome: string, summary: string) => post(`/episodes/${id}/close`, { outcome, summary }),
  relabel: (id: string, hindsight_goal: string) => post(`/episodes/${id}/relabel`, { hindsight_goal }),
  setSplit: (id: string, split: string) => post(`/episodes/${id}/split`, { split }),
  takeOver: (id: string) => post(`/episodes/${id}/take-over`),
  replay: (id: string) => post<{ replay_episode: string; reproduced: boolean; steps: any[] }>(`/episodes/${id}/replay`),
  layout: (eventId: number) => get<Layout>(`/events/${eventId}/layout`),
  ping: () => get<{ reachable: boolean; models?: string[]; model_available?: boolean; error?: string; base_url: string; model: string }>('/agent/ping'),
  startAgent: (b: Record<string, unknown>) => post<AgentRun>('/agent/runs', b),
  agentRuns: () => get<{ runs: AgentRun[] }>('/agent/runs'),
  stopAgent: (id: string) => post(`/agent/runs/${id}/stop`),
  brief: (id: string) => get<string>(`/agent/brief/${id}`),
  search: (q: string, episodeId?: string) =>
    get<any>(`/knowledge/search?q=${encodeURIComponent(q)}${episodeId ? `&episode_id=${episodeId}` : ''}`),
  playbook: () => get<{ entries: PlaybookEntry[]; threshold: number; gate?: { min_support?: number; min_precision?: number } }>('/knowledge/playbook'),
  editEntry: (id: string, b: { advice?: string; status?: string }) => patch<PlaybookEntry>(`/knowledge/playbook/${id}`, b),
  wiki: () => get<{ pages: { path: string; size: number }[] }>('/knowledge/wiki'),
  page: (path: string) => get<string>(`/knowledge/wiki/${path}`),
  savePage: (path: string, body: string) => put(`/knowledge/wiki/${path}`, { body }),
  rules: () => get<{ rules: { id: string; module: string; name: string; description: string }[]; blocks: { id: string; description: string; stage: string; origin: string }[] }>('/knowledge/rules'),
  cases: () => get<{ cases: any[] }>('/knowledge/cases'),
  gaps: () => get<{ gaps: any[] }>('/knowledge/gaps'),
  lint: () => post<{ entries: number; flagged: { id: string; note: string }[]; episodes_scanned: number }>('/knowledge/lint'),
  predictor: () => get<any>('/predictor'),
  train: () => post<any>('/predictor/train'),
  rank: (id: string) => get<{ ranking: any[] }>(`/predictor/rank/${id}`),
  datasetSummary: () => get<{ sft: number; dpo: number; agl_tasks: number }>('/datasets/summary'),
  exportDataset: (kind: string) => post<any>('/datasets/export', { kind }),
  exports: () => get<{ exports: { name: string; size: number; mtime: number }[] }>('/datasets/exports'),
  explore: (b: Record<string, unknown>) => post<Job>('/explore', b),
  evalTestset: () => get<{ tasks: any[]; variants: Record<string, string> }>('/eval/testset'),
  evaluate: (variant: string) => post<Job>('/eval', { variant }),
  evalHistory: () => get<{ runs: any[] }>('/eval/history'),
  sweep: (b: Record<string, unknown>) => post<Job & { episode_id: string }>('/sweeps', b),
  jobs: () => get<{ jobs: Job[] }>('/jobs'),
  job: (id: string) => get<Job>(`/jobs/${id}`),
  stopJob: (id: string) => post(`/jobs/${id}/stop`),
}
