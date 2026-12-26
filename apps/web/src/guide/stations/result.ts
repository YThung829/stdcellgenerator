/** Shared by stations 4–6: the episode's best result, and the best record for the same cell. */
import { useQuery } from '@tanstack/react-query'
import { api, type Episode, type StepResult } from '../../platform/api'
import { dataOf, useSoft } from '../gapi'
import type { Verdict } from '../kit'

export type Best = StepResult & { seq: number; event_id: number }

export function useEpisode(id: string | null) {
  return useQuery({
    queryKey: ['episode', id],
    queryFn: () => api.episode(id!),
    enabled: !!id,
    refetchInterval: (q) => (q.state.data && !q.state.data.state?.best_result && q.state.data.status === 'open' ? 4000 : false),
  })
}

export function bestOf(ep: Episode | undefined): Best | null {
  const s = ep?.state
  return (s?.best_result ?? s?.last_result ?? null) as Best | null
}

export const num = (m: Record<string, unknown> | undefined, k: string): number | null => {
  const v = m?.[k]
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}

interface BestKnown { preset: string; cell: string; score: number; episode_id: string; source?: string }

/**
 * The best record for the same cell and process: the platform's best-known
 * table (GET /bridge/best-known, includes imported experiment runs) or, for
 * uploaded netlists / before that endpoint answers, the lowest-objective
 * other episode on the same cell, process and netlist.
 */
export function useBestRecord(ep: Episode | undefined) {
  const cfg = ep?.initial_config
  const bk = useSoft<{ best_known: BestKnown[] }>(['best-known'], cfg && !cfg.netlist_id ? '/bridge/best-known' : null)
  const known = dataOf(bk.data)?.best_known?.find((b) => b.cell === cfg?.cell && b.preset === cfg?.preset)
  const list = useQuery({
    queryKey: ['episodes', 'all-500'],
    queryFn: () => api.episodes('?limit=500'),
    enabled: !!cfg,
    staleTime: 30_000,
  })
  const scanned = (list.data?.episodes ?? [])
    .filter((e) => e.id !== ep?.id && e.initial_config?.cell === cfg?.cell && e.initial_config?.preset === cfg?.preset
      && (e.initial_config?.netlist_id ?? null) === (cfg?.netlist_id ?? null) && typeof e.best_objective === 'number'
      // The list's score may come from a step without wires; only a finished, checked record can be the one to beat.
      && e.status === 'success')
    .sort((a, b) => (a.best_objective as number) - (b.best_objective as number))[0]
  // The best-known table holds checked results only, so it wins whenever it names another episode.
  const rival = known && known.episode_id !== ep?.id
    ? { id: known.episode_id, best_objective: known.score } : scanned
  const detail = useQuery({
    queryKey: ['episode', rival?.id],
    queryFn: () => api.episode(rival!.id),
    enabled: !!rival,
    staleTime: 60_000,
  })
  return { loading: list.isLoading || detail.isLoading, rival, best: bestOf(detail.data), count: list.data?.episodes.length }
}

export interface Check { key: 'solver' | 'structure' | 'lvs'; verdict: Verdict; why: string }

export function threeChecks(r: Best | null): Check[] {
  const c = r?.verifier?.checks ?? {}
  const solved = !!r && ['OPTIMAL', 'FEASIBLE'].includes(String(r.status).toUpperCase())
  const plainReason = (reason?: string) => {
    if (!reason) return '這次沒有檢查。'
    if (/no layout/i.test(reason)) return '沒有版面，所以沒檢查。'
    if (/nothing routed|placement only|not routed/i.test(reason)) return '只擺放了電晶體，還沒接線，所以沒檢查。'
    return `這次沒有檢查（${reason}）。`
  }
  const count = (v: unknown) => (Array.isArray(v) ? v.length : typeof v === 'number' ? v : 0)
  const st = c.structure, lvs = c.lvs
  return [
    {
      key: 'solver', verdict: !r ? 'wait' : solved ? 'pass' : 'fail',
      why: !r ? '還沒有結果。' : solved
        ? (String(r.status).toUpperCase() === 'OPTIMAL' ? '電腦找到了最好的排法。' : '電腦找到了可以用的排法。')
        : '電腦在時間內沒有找到排法。',
    },
    {
      key: 'structure', verdict: !st || st.pass === null || st.pass === undefined ? 'none' : st.pass ? 'pass' : 'fail',
      why: !st || st.pass == null ? plainReason(st?.reason) : st.pass ? '走線沒有斷掉，也沒有重疊。' : `走線有 ${count(st.violations)} 個問題。`,
    },
    {
      key: 'lvs', verdict: !lvs || lvs.pass === null || lvs.pass === undefined ? 'none' : lvs.pass ? 'pass' : 'fail',
      why: !lvs || lvs.pass == null ? plainReason(lvs?.reason) : lvs.pass ? '版面的接法和電路檔一樣。' : `接法和電路檔有 ${count(lvs.violations)} 處不一樣。`,
    },
  ]
}
