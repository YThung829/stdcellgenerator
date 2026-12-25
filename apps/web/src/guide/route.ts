/** Hash routes. `#/workbench/ep_x` style links from the old studio keep working. */
import { useEffect, useState } from 'react'
import type { IconName } from './icons'

export type Advanced = 'develop' | 'experiment' | 'workbench' | 'episodes' | 'knowledge' | 'training'
export type Route =
  | { page: 'start' }
  | { page: 'station'; n: number }
  | { page: 'status' }
  | { page: 'agents' }
  | { page: 'advanced' }
  | { page: 'settings' }
  | { page: Advanced; ep: string | null }

const ADVANCED: Advanced[] = ['develop', 'experiment', 'workbench', 'episodes', 'knowledge', 'training']

export function parse(hash: string): Route {
  const [, a, b] = hash.replace(/^#/, '').split('/')
  if (a === 'station') {
    const n = Number(b)
    return n >= 1 && n <= 6 ? { page: 'station', n } : { page: 'start' }
  }
  if (a === 'status' || a === 'agents' || a === 'advanced' || a === 'settings') return { page: a }
  if ((ADVANCED as string[]).includes(a)) return { page: a as Advanced, ep: b || null }
  return { page: 'start' }
}

export function href(r: Route): string {
  switch (r.page) {
    case 'start': return '#/start'
    case 'station': return `#/station/${r.n}`
    case 'status': case 'agents': case 'advanced': case 'settings': return `#/${r.page}`
    default: return `#/${r.page}${r.ep ? `/${r.ep}` : ''}`
  }
}

export const go = (r: Route) => { window.location.hash = href(r) }
export const stationHref = (n: number) => href({ page: 'station', n })

export function useRoute(): Route {
  const [route, setRoute] = useState(() => parse(window.location.hash))
  useEffect(() => {
    const on = () => setRoute(parse(window.location.hash))
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])
  return route
}

export interface StationMeta { n: number; name: string; icon: IconName; line: string }
export const STATIONS: StationMeta[] = [
  { n: 1, name: '放電路', icon: 'upload', line: '上傳電路檔，或點一個範例。' },
  { n: 2, name: '選製程', icon: 'layers', line: '點一張製程卡。' },
  { n: 3, name: '開始排版', icon: 'play', line: '讓 AI 做，或一鍵求解。' },
  { n: 4, name: '看結果', icon: 'eye', line: '看版面圖和三個檢查。' },
  { n: 5, name: '拿檔案', icon: 'download', line: '下載檔案，或複製路徑。' },
  { n: 6, name: '教系統', icon: 'sparkle', line: '說好或不好，系統會學。' },
]

export interface AdvancedMeta { key: Advanced | 'status' | 'agents'; name: string; icon: IconName; line: string }
export const ADVANCED_PAGES: AdvancedMeta[] = [
  { key: 'knowledge', name: '知識庫', icon: 'book', line: '系統學到的建議和規則。' },
  { key: 'training', name: '訓練（預測器＋微調）', icon: 'chart', line: '訓練預測器、微調 AI 模型、評估。' },
  { key: 'experiment', name: '實驗區', icon: 'flask', line: '一次跑很多顆 cell，比較方法。' },
  { key: 'develop', name: '開發區', icon: 'code', line: '和 agent 一起寫新的排版積木。' },
  { key: 'workbench', name: 'Agent 工作台', icon: 'hand', line: '一步一步操作，或看 AI 怎麼做。' },
  { key: 'episodes', name: '工作紀錄', icon: 'list', line: '所有排版紀錄，可以重播。' },
  { key: 'status', name: '系統狀態', icon: 'pulse', line: '資料飛輪和健康檢查。' },
  { key: 'agents', name: '給 Agent 用', icon: 'plug', line: 'A2A、MCP、AG-UI 的接法。' },
]
