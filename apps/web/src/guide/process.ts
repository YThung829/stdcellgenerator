/** One plain line per process, and a short friendly name. */
export const PROCESS: Record<string, { name: string; line: string; term?: string; level: 'main' | 'hard' }> = {
  FinFET_4T_SH: { name: 'FinFET 標準款', line: '最常用。4 條走線軌道。第一次建議選這個。', term: 'finfet', level: 'main' },
  CFET_4T_SH: { name: 'CFET 疊層款', line: '兩種電晶體上下疊起來。面積可以更小。', term: 'cfet', level: 'main' },
  QFET_4T_SH: { name: 'QFET 新結構', line: '另一種新結構。走線間距和 FinFET 不同。', term: 'qfet', level: 'main' },
  FinFET_4T_SH_M1C3: { name: 'FinFET 少一些 M1', line: '每 3 條 M1 走線關掉 1 條。中等難度。', level: 'hard' },
  FinFET_4T_SH_1M2: { name: 'FinFET 只有 1 條 M2', line: 'M2 只剩 1 條軌道。比較難接線。', level: 'hard' },
  FinFET_4T_SH_0M2: { name: 'FinFET 沒有 M2', line: '完全沒有 M2，只能用下面兩層接線。', level: 'hard' },
  FinFET_3T_SH: { name: 'FinFET 窄版（3 軌）', line: '少一條軌道。簡單的 cell 也會變難。', level: 'hard' },
  FinFET_2M0_SH: { name: 'FinFET 只有 2 條 M0', line: '小的 cell 可以。大的 cell 很難排。', level: 'hard' },
  FinFET_3T_SH_M1C3: { name: 'FinFET 最難款', line: '軌道少，M1 也關掉一些。很難。', level: 'hard' },
}
export const processName = (p: string | null | undefined) => (p ? PROCESS[p]?.name ?? p : '—')
