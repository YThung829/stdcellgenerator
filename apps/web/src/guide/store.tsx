/** The provider for the reading settings and the journey (see journey.ts). */
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import {
  DEFAULT_SETTINGS, EMPTY_JOURNEY, JOURNEY_KEY, RESET_AFTER, SETTINGS_KEY, StoreCtx, load,
  type Journey, type Settings,
} from './journey'
import { dropRun } from './run'

export function StoreProvider({ children }: { children: ReactNode }) {
  const [settings, setS] = useState<Settings>(() => load(SETTINGS_KEY, DEFAULT_SETTINGS))
  const [journey, setJ] = useState<Journey>(() => {
    const j = load(JOURNEY_KEY, EMPTY_JOURNEY)
    return { ...j, files: Array.isArray(j.files) ? j.files : [], shownEntries: Array.isArray(j.shownEntries) ? j.shownEntries : [] }
  })

  useEffect(() => {
    const html = document.documentElement
    html.dataset.text = settings.text
    html.dataset.spacing = settings.spacing
    html.dataset.motion = settings.motion
    html.lang = 'zh-Hant-TW'
    localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings))
  }, [settings])
  useEffect(() => { localStorage.setItem(JOURNEY_KEY, JSON.stringify(journey)) }, [journey])

  // Another circuit or process: the old run's lines (and a run still going) no longer apply.
  useEffect(() => dropRun, [journey.cell, journey.preset, journey.netlistId, journey.confidential])

  const setSettings = useCallback((p: Partial<Settings>) => setS((s) => ({ ...s, ...p })), [])
  const update = useCallback((p: Partial<Journey>) => setJ((j) => ({ ...j, ...p })), [])
  const choose = useCallback((_station: 1 | 2, p: Partial<Journey>) => setJ((j) => {
    const changed = Object.entries(p).some(([k, v]) => JSON.stringify(j[k as keyof Journey]) !== JSON.stringify(v))
    if (!changed) return j
    return { ...j, ...RESET_AFTER[2], ...p }
  }), [])
  const reset = useCallback((keepTour = false) => setJ((j) => ({ ...EMPTY_JOURNEY, tour: keepTour ? j.tour : false })), [])

  const value = useMemo(() => ({ settings, setSettings, journey, update, choose, reset }),
    [settings, setSettings, journey, update, choose, reset])
  return <StoreCtx.Provider value={value}>{children}</StoreCtx.Provider>
}
