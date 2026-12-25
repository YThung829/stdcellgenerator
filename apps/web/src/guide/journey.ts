/**
 * Two small pieces of state that outlive a reload (localStorage):
 *  - reading settings (text size, extra spacing), applied to <html>;
 *  - the journey: what the reader has chosen and finished in the six stations.
 * The provider component lives in store.tsx.
 */
import { createContext, useContext } from 'react'

// ----------------------------------------------------------------- settings
export type TextSize = 'm' | 'l' | 'xl'
export interface Settings { text: TextSize; spacing: 'normal' | 'wide'; motion: 'on' | 'off' }
export const SETTINGS_KEY = 'cellgen.reading.v1'
export const DEFAULT_SETTINGS: Settings = { text: 'm', spacing: 'normal', motion: 'on' }

export function load<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key)
    return raw ? { ...fallback, ...JSON.parse(raw) } : fallback
  } catch {
    return fallback
  }
}

// ------------------------------------------------------------------ journey
export type Mode = 'agent' | 'solve' | 'manual'
/** One result file as the API lists it (GET /episodes/{id}/files, RUN_FINISHED.result.files). */
export interface FileInfo { kind: string; name: string; url: string; mime?: string; bytes?: number; path?: string }
export interface Journey {
  source: 'sample' | 'upload' | null
  netlistId: string | null
  netlistName: string | null
  fileName: string | null
  cells: { cell: string; transistors?: number; nets?: number }[]
  cell: string | null
  confidential: boolean
  preset: string | null
  mode: Mode | null
  episodeId: string | null
  runFinished: boolean
  outcome: string | null
  bestObjective: number | null
  files: FileInfo[]
  /** Seen in the AG-UI briefing: which predictor version and knowledge entries the AI was shown. */
  predictorVersion: number | null
  shownEntries: string[]
  seen4: boolean
  got5: boolean
  feedback: { verdict: 'good' | 'bad'; comment: string; at: number; via: string } | null
  tour: boolean
}
export const JOURNEY_KEY = 'cellgen.journey.v1'
export const EMPTY_JOURNEY: Journey = {
  source: null, netlistId: null, netlistName: null, fileName: null, cells: [], cell: null, confidential: false,
  preset: null, mode: null, episodeId: null, runFinished: false, outcome: null, bestObjective: null, files: [],
  predictorVersion: null, shownEntries: [], seen4: false, got5: false, feedback: null, tour: false,
}

/** The run ended without any layout: nothing to look at, so station 3 is not done. */
export const noLayout = (j: Journey) => j.runFinished && j.bestObjective == null && j.outcome !== 'success'

/** What each station needs to call itself done. */
export function stationDone(j: Journey, n: number): boolean {
  switch (n) {
    case 1: return !!j.cell
    case 2: return !!j.preset
    case 3: return !!j.episodeId && j.runFinished && !noLayout(j)
    case 4: return j.seen4
    case 5: return j.got5
    case 6: return !!j.feedback
    default: return false
  }
}
/** The first station not done yet (7 when everything is done). */
export function currentStation(j: Journey): number {
  for (let n = 1; n <= 6; n++) if (!stationDone(j, n)) return n
  return 7
}

/** Clearing a choice clears everything that was built on it. */
export const RESET_AFTER: Record<number, Partial<Journey>> = {
  2: { mode: null, episodeId: null, runFinished: false, outcome: null, bestObjective: null, files: [], predictorVersion: null, shownEntries: [], seen4: false, got5: false, feedback: null },
}

export interface Ctx {
  settings: Settings
  setSettings: (s: Partial<Settings>) => void
  journey: Journey
  update: (p: Partial<Journey>) => void
  /** Change a station's choice and drop what depended on it. */
  choose: (station: 1 | 2, p: Partial<Journey>) => void  // station kept for readability at call sites
  reset: (keepTour?: boolean) => void
}
export const StoreCtx = createContext<Ctx | null>(null)


export function useStore(): Ctx {
  const c = useContext(StoreCtx)
  if (!c) throw new Error('StoreProvider missing')
  return c
}
