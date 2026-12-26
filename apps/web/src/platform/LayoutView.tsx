import { useMemo, useState } from 'react'
import type { Layout } from './api'

const LAYER = ['var(--color-m0)', 'var(--color-m1)', 'var(--color-m2)', '#9b8cd9', '#6fc3b2']
const WIDTH = [5, 4, 3.4, 3, 3]

/**
 * The solved cell, drawn the way a layout viewer would: diffusion and gate
 * for each transistor, wires coloured by metal layer, vias as squares.
 * Hover a net to isolate it -- the quickest way to see why routing is hard.
 */
export function LayoutView({ layout, height = 360 }: { layout: Layout | null; height?: number }) {
  const [focus, setFocus] = useState<string | null>(null)
  const geom = useMemo(() => {
    if (!layout) return null
    const xs: number[] = [], ys: number[] = []
    for (const p of layout.placement) { xs.push(p.x, p.x + p.width); ys.push(p.y, p.y + p.height) }
    for (const s of layout.segments) { xs.push(s.a[2], s.b[2]); ys.push(s.a[1], s.b[1]) }
    if (!xs.length) return null
    const pad = 24
    const minX = Math.min(...xs) - pad, maxX = Math.max(...xs) + pad
    const minY = Math.min(...ys) - pad, maxY = Math.max(...ys) + pad
    const nets = [...new Set(layout.segments.map((s) => s.net))].sort()
    const used = [...new Set(layout.segments.flatMap((s) => [s.a[0], s.b[0]]))].sort((a, b) => a - b)
    return { minX, maxX, minY, maxY, nets, used }
  }, [layout])
  const layerName = (z: number) => layout?.layer_names?.[z] ?? `z${z}`

  if (!layout || !geom) {
    return (
      <div style={{ height }} className="flex items-center justify-center rounded border border-dashed border-ink-700 text-[13px] text-ink-500">
        還沒有版面。先按「執行並求解」，版面會畫在這裡。
      </div>
    )
  }
  const { minX, maxX, minY, maxY, nets } = geom
  const W = maxX - minX, H = maxY - minY
  const fy = (y: number) => maxY - (y - minY) // flip: PMOS row on top
  const dim = (net: string) => (focus && focus !== net ? 0.12 : 1)

  return (
    <div className="flex gap-3">
      <svg viewBox={`${minX} ${minY} ${W} ${H}`} style={{ height }} className="min-w-0 flex-1 rounded bg-ink-950"
        role="img" aria-label="版面圖">
        {/* track grid */}
        {Array.from({ length: Math.ceil(W / 15) + 1 }, (_, i) => minX + i * 15).map((x) => (
          <line key={`g${x}`} x1={x} x2={x} y1={minY} y2={maxY} stroke="var(--color-ink-100)" strokeOpacity={0.06} strokeWidth={0.6} />
        ))}
        {layout.placement.map((p) => {
          const y0 = fy(p.y + p.height)
          const nmos = p.model.toUpperCase().includes('N')
          return (
            <g key={p.name} opacity={focus ? 0.35 : 1}>
              <rect x={p.x} y={y0} width={p.width} height={p.height} rx={2}
                fill="var(--color-diff)" fillOpacity={nmos ? 0.16 : 0.24} stroke="var(--color-diff)" strokeOpacity={0.6} strokeWidth={0.8} />
              <line x1={p.x + p.width / 2} x2={p.x + p.width / 2} y1={y0 - 6} y2={y0 + p.height + 6}
                stroke="var(--color-poly)" strokeWidth={4} strokeOpacity={0.75} />
              <text x={p.x + 4} y={y0 + 11} fontSize={8.5} fill="var(--color-ink-300)" fontFamily="IBM Plex Mono">
                {p.name}{p.flip ? ' ↔' : ''}
              </text>
              <text x={p.x + 4} y={y0 + p.height - 4} fontSize={7.5} fill="var(--color-ink-500)" fontFamily="IBM Plex Mono">
                {p.src_net} · {p.gate_net} · {p.drn_net}
              </text>
            </g>
          )
        })}
        {layout.segments.map((s, i) => {
          const [la, ra, ca] = s.a, [lb, rb, cb] = s.b
          if (la === lb) {
            return (
              <line key={i} x1={ca} y1={fy(ra)} x2={cb} y2={fy(rb)} stroke={LAYER[la] ?? 'var(--color-ink-100)'}
                strokeWidth={WIDTH[la] ?? 3} strokeLinecap="round" opacity={dim(s.net)}
                onMouseEnter={() => setFocus(s.net)} onMouseLeave={() => setFocus(null)}>
                <title>{`${s.net}  ${layerName(la)}`}</title>
              </line>
            )
          }
          return (
            <rect key={i} x={ca - 3.5} y={fy(ra) - 3.5} width={7} height={7} fill="var(--color-ink-950)"
              stroke={LAYER[Math.max(la, lb)]} strokeWidth={1.6} opacity={dim(s.net)}>
              <title>{`${s.net}  via ${layerName(la)}→${layerName(lb)}`}</title>
            </rect>
          )
        })}
      </svg>
      <div className="w-28 shrink-0 space-y-3 text-xs">
        <div className="space-y-1">
          {geom.used.map((z) => (
            <div key={z} className="flex items-center gap-2 text-ink-300">
              <span className="h-1 w-5 rounded" style={{ background: LAYER[z] ?? 'var(--color-ink-100)' }} />{layerName(z)}
            </div>
          ))}
          <div className="flex items-center gap-2 text-ink-300"><span className="h-2.5 w-2.5 rounded-sm border border-diff bg-diff/20" />diffusion</div>
          <div className="flex items-center gap-2 text-ink-300"><span className="h-2.5 w-1 rounded-sm bg-poly" />gate</div>
        </div>
        <div>
          <div className="mb-1 text-ink-500">nets（滑過看單一條）</div>
          <div className="flex flex-wrap gap-1">
            {nets.map((n) => (
              <button key={n} onMouseEnter={() => setFocus(n)} onMouseLeave={() => setFocus(null)} onFocus={() => setFocus(n)} onBlur={() => setFocus(null)}
                className={`rounded border px-1 font-mono text-xs ${focus === n ? 'border-m1 text-m1' : 'border-ink-700 text-ink-300'}`}>
                {n}
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
