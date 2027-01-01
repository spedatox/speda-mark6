// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import { memo, useMemo, useRef, useState } from 'react'
import { MAP_RADIUS, isOverdue, layoutMap, mapLabels } from '../lib/iacon'
import type { BankId, IaconBoard, IaconRecord, MapPoint } from '../lib/iacon'
import { useT } from '../lib/i18n'

const short = (text: string, most = 26) => (text.length > most ? `${text.slice(0, most - 1).trimEnd()}…` : text)
const line = (a: MapPoint, b: MapPoint) =>
  `M${a.x.toFixed(1)} ${a.y.toFixed(1)}Q${((a.x + b.x) * 0.3).toFixed(1)} ${((a.y + b.y) * 0.3).toFixed(1)} ${b.x.toFixed(1)} ${b.y.toFixed(1)}`

/** Nothing in here depends on what is chosen, so choosing never redraws the whole memory. */
const Field = memo(function Field({ points, threads }: { points: MapPoint[]; threads: string }) {
  return <>
    <path className="iac-threads" d={threads} />
    {points.map(p => <circle key={p.record.record_id} cx={p.x} cy={p.y} r={p.size} data-bank={p.record.bank} data-overdue={isOverdue(p.record) || undefined} />)}
  </>
})

/** All of Iacon in one picture. The lists beside it hold the same records, so the
 *  picture itself stays out of the way of the keyboard and screen readers. */
export default function IaconMap({ board, bank, lit, onBank, onRecord }: {
  board: IaconBoard
  bank: BankId | null
  /** Records to light up: the open one and its connections, a chapter, or a search. */
  lit: { center: string | null; ids: Set<string> } | null
  onBank: (bank: BankId) => void
  onRecord: (record: IaconRecord) => void
}) {
  const t = useT().iacon
  const svg = useRef<SVGSVGElement>(null)
  const [over, setOver] = useState<MapPoint | null>(null)
  const { points, sectors, byId, threads, names } = useMemo(() => {
    const { points, sectors } = layoutMap(board)
    const byId = new Map(points.map(p => [p.record.record_id, p]))
    const threads = points.flatMap(p => p.record.related.filter(r => p.record.record_id < r.record_id)
      .map(r => byId.get(r.record_id)).filter((q): q is MapPoint => !!q).map(q => line(p, q))).join('')
    return { points, sectors, byId, threads, names: mapLabels(points) }
  }, [board])

  const nearest = (e: React.MouseEvent) => {
    const box = svg.current?.getScreenCTM()
    if (!box) return null
    const at = new DOMPoint(e.clientX, e.clientY).matrixTransform(box.inverse())
    let best: MapPoint | null = null, far = 18
    for (const p of points) {
      const d = Math.hypot(p.x - at.x, p.y - at.y) - p.size
      if (d < far) { far = d; best = p }
    }
    return best
  }
  const center = lit?.center ? byId.get(lit.center) : undefined
  const litPoints = lit ? [...lit.ids].map(id => byId.get(id)).filter((p): p is MapPoint => !!p) : []
  const labels = lit
    ? [...(center ? [center] : []), ...mapLabels(litPoints.filter(p => p !== center), 8)]
    : bank ? names.filter(p => p.record.bank === bank) : names
  const shown = over && !labels.includes(over) ? [...labels.filter(p => Math.abs(p.y - over.y) > 30 || Math.abs(p.x - over.x) > 180), over] : labels

  return <svg ref={svg} className="iac-map" viewBox="-446 -446 892 892" role="img" aria-label={t.map}
    data-dim={lit ? 'lit' : bank ? 'bank' : undefined} data-over={over ? '' : undefined}
    onMouseMove={e => setOver(nearest(e))} onMouseLeave={() => setOver(null)}
    onClick={e => { const p = nearest(e); if (p) onRecord(p.record) }}>
    {bank && !lit && <style>{`.iac-map circle[data-bank='${bank}']{opacity:1}`}</style>}
    <Field points={points} threads={threads} />
    {center && <path className="iac-thread-lit" d={litPoints.filter(p => p !== center).map(p => line(center, p)).join('')} />}
    {litPoints.map(p => <circle key={p.record.record_id} className="iac-lit" cx={p.x} cy={p.y} r={p.size + (p === center ? 4 : 1)} data-bank={p.record.bank} />)}
    {sectors.map(s => {
      // The name follows the rim, and turns over on the lower half so it is never upside down.
      const mid = (s.from + s.to) / 2, under = Math.sin(mid) > 0.1, r = MAP_RADIUS + (under ? 34 : 21), wide = 0.6
      const [a, b] = under ? [mid + wide, mid - wide] : [mid - wide, mid + wide]
      return <g key={s.id} className="iac-sector" data-on={bank === s.id || undefined} onClick={e => { e.stopPropagation(); onBank(s.id) }}>
        <path d={`M${Math.cos(s.from) * (MAP_RADIUS + 10)} ${Math.sin(s.from) * (MAP_RADIUS + 10)}A${MAP_RADIUS + 10} ${MAP_RADIUS + 10} 0 ${s.to - s.from > Math.PI ? 1 : 0} 1 ${Math.cos(s.to) * (MAP_RADIUS + 10)} ${Math.sin(s.to) * (MAP_RADIUS + 10)}`} />
        <path id={`iac-rim-${s.id}`} className="iac-rim" d={`M${Math.cos(a) * r} ${Math.sin(a) * r}A${r} ${r} 0 0 ${under ? 0 : 1} ${Math.cos(b) * r} ${Math.sin(b) * r}`} />
        <text textAnchor="middle"><textPath href={`#iac-rim-${s.id}`} startOffset="50%">{t.banks[s.id]}</textPath></text>
      </g>
    })}
    {shown.map(p => <text key={p.record.record_id} className="iac-name" data-strong={p === over || p === center || undefined}
      x={p.x} y={p.y - p.size - 7} textAnchor={p.x > 300 ? 'end' : p.x < -300 ? 'start' : 'middle'}>{short(p.record.title)}</text>)}
  </svg>
}
