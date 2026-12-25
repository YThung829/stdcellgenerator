/** Knowledge entries in plain words, and the precision gate's arithmetic (no components here). */
import type { PlaybookEntry } from '../platform/api'
import { TOOL_WORDS } from './run'

export interface GateInfo { on?: boolean; min_support?: number; min_precision?: number; lower_bound?: boolean; threshold?: number }
export type GateEntry = PlaybookEntry & {
  fired?: number; correct?: number; precision_lb?: number | null; verified?: boolean
}
export interface PlaybookView { entries: GateEntry[]; threshold?: number; gate?: GateInfo }

const TAG_WORDS: Record<string, string> = {
  'size:small': '小的 cell', 'size:medium': '中等的 cell', 'size:large': '大的 cell',
  'state:unsolved': '還沒排出來', 'routing:m2_heavy': 'M2 走線很多', 'routing:via_heavy': '通孔很多',
  'routing:hotspot': '走線擠在一起', 'model:pinned': '有電晶體被固定', 'model:placement_only': '只擺放、不接線',
  'model:relaxed_rules': '有規則被放寬',
}
/** "size:medium & model:pinned" -> 「中等的 cell，有電晶體被固定」 */
export function whenWords(e: { condition?: string }): string {
  return (e.condition ?? '').split('&').map((t) => t.trim()).filter(Boolean).map((t) => TAG_WORDS[t] ?? t).join('，')
}
/** The action in plain words; free-text insights keep their own sentence (written by the AI, often in English). */
export function whatWords(e: { action?: string | null; advice?: string; id: string }): string {
  if (!e.action) return e.advice || e.id
  const name = e.action.split('{')[0]
  return TOOL_WORDS[name] ?? e.action
}
/** How many uses, all of them right, a new entry needs before the 95% lower bound clears the gate. */
export function perfectRunsNeeded(g: GateInfo | undefined): number {
  const p = g?.min_precision ?? 0.8, support = g?.min_support ?? 5
  if (g?.lower_bound === false) return support
  const z2 = 1.96 * 1.96
  return Math.max(support, Math.ceil((p * z2) / (1 - p)))
}
