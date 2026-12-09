// Chart building blocks. One series colour (validated: contrast >= 3:1 on white, inside the lightness band);
// identity is carried by the row label, never by colour; every value is printed, so the list is its own
// table view. Hover or keyboard focus shows the exact value and share.

import { useState } from 'react'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis } from 'recharts'
import { ms } from '../lib/format'

export const SERIES_1 = '#0d9488' // teal-600: validated (lightness band, chroma, >= 3:1 on white)

export function BarList({ data, format = (v) => String(v), label, emptyText = 'No data' }: {
  data: Array<{ name: string; value: number; hint?: string }>
  format?: (v: number) => string
  label: string
  emptyText?: string
}) {
  const [hover, setHover] = useState<string | null>(null)
  const max = Math.max(0, ...data.map((d) => d.value))
  const total = data.reduce((a, d) => a + d.value, 0)
  if (data.length === 0) return <p className="py-4 text-center text-xs text-slate-500">{emptyText}</p>
  return (
    <ul className="flex flex-col gap-2" aria-label={label}>
      {data.map((d) => {
        const width = max > 0 ? Math.max(2, (d.value / max) * 100) : 0
        const share = total > 0 ? `${((d.value / total) * 100).toFixed(1)}% of total` : ''
        return (
          <li
            key={d.name}
            tabIndex={0}
            className="relative grid grid-cols-[minmax(7rem,11rem)_1fr_auto] items-center gap-3 rounded text-xs outline-none"
            onMouseEnter={() => setHover(d.name)}
            onMouseLeave={() => setHover(null)}
            onFocus={() => setHover(d.name)}
            onBlur={() => setHover(null)}
          >
            <span className="truncate text-slate-600" title={d.name}>
              {d.name}
            </span>
            <span className="h-2 rounded-r-[4px] bg-slate-100">
              <span className="block h-2 rounded-r-[4px]" style={{ width: `${width}%`, background: SERIES_1 }} />
            </span>
            <span className="min-w-12 text-right font-medium tabular-nums text-slate-800">{format(d.value)}</span>
            {hover === d.name && (
              <span
                role="tooltip"
                className="pointer-events-none absolute -top-8 left-1/3 z-10 whitespace-nowrap rounded bg-slate-900 px-2 py-1 text-[11px] text-white shadow"
              >
                {d.name}: {format(d.value)}
                {share && ` · ${share}`}
                {d.hint && ` · ${d.hint}`}
              </span>
            )}
          </li>
        )
      })}
    </ul>
  )
}

export function recordToBars(record: Record<string, number> | undefined): Array<{ name: string; value: number }> {
  return Object.entries(record ?? {})
    .map(([name, value]) => ({ name, value }))
    .sort((a, b) => b.value - a.value)
}

/** Requests per time bucket, counted from real trace timestamps (single series, direct tooltip). */
export function VolumeChart({ points, bucket }: { points: Array<{ t: number }>; bucket: 'minute' | 'hour' | 'day' }) {
  const size = bucket === 'minute' ? 60_000 : bucket === 'hour' ? 3_600_000 : 86_400_000
  const counts = new Map<number, number>()
  for (const p of points) {
    const k = Math.floor(p.t / size) * size
    counts.set(k, (counts.get(k) ?? 0) + 1)
  }
  const data = [...counts.entries()].sort((a, b) => a[0] - b[0]).map(([t, n]) => ({ t, n }))
  if (data.length === 0) return <p className="py-8 text-center text-xs text-slate-500">No requests in this window.</p>
  const fmt = (t: number) =>
    bucket === 'day'
      ? new Date(t).toLocaleDateString('en-GB', { day: '2-digit', month: 'short' })
      : new Date(t).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
  return (
    <div className="h-56" role="img" aria-label={`Request volume per ${bucket}: ${data.map((d) => `${fmt(d.t)} ${d.n}`).join(', ')}`}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 8, right: 8, bottom: 4, left: -16 }}>
          <CartesianGrid stroke="#e2e8f0" vertical={false} />
          <XAxis dataKey="t" tickFormatter={fmt} tick={{ fontSize: 11, fill: '#64748b' }} stroke="#cbd5e1" />
          <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: '#64748b' }} stroke="#cbd5e1" />
          <Tooltip
            cursor={{ fill: '#f1f5f9' }}
            content={({ active, payload }) => {
              const d = active && payload?.[0] ? (payload[0].payload as { t: number; n: number }) : null
              if (!d) return null
              return (
                <div className="rounded bg-slate-900 px-2.5 py-1.5 text-[11px] text-white shadow">
                  {fmt(d.t)} · <span className="font-semibold">{d.n}</span> request{d.n === 1 ? '' : 's'}
                </div>
              )
            }}
          />
          <Bar dataKey="n" fill={SERIES_1} radius={[4, 4, 0, 0]} maxBarSize={36} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}

interface LatencyPoint {
  t: number
  latency: number
  status: string
  preview: string
}

/** Latency of individual requests over time: one dot per request, single series. */
export function LatencyScatter({ points }: { points: LatencyPoint[] }) {
  if (points.length === 0) return <p className="py-8 text-center text-xs text-slate-500">No requests in this window.</p>
  return (
    <div className="h-56" role="img" aria-label={`Latency of ${points.length} recent requests`}>
      <ResponsiveContainer width="100%" height="100%">
        <ScatterChart margin={{ top: 8, right: 12, bottom: 4, left: 4 }}>
          <CartesianGrid stroke="#e2e8f0" strokeDasharray="0" vertical={false} />
          <XAxis
            dataKey="t"
            type="number"
            domain={['dataMin', 'dataMax']}
            tickFormatter={(t: number) => new Date(t).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}
            tick={{ fontSize: 11, fill: '#64748b' }}
            stroke="#cbd5e1"
          />
          <YAxis
            dataKey="latency"
            type="number"
            tickFormatter={(v: number) => ms(v)}
            tick={{ fontSize: 11, fill: '#64748b' }}
            stroke="#cbd5e1"
            width={56}
          />
          <Tooltip
            cursor={{ stroke: '#94a3b8', strokeWidth: 1 }}
            content={({ active, payload }) => {
              const p = active && payload?.[0] ? (payload[0].payload as LatencyPoint) : null
              if (!p) return null
              return (
                <div className="max-w-xs rounded bg-slate-900 px-2.5 py-1.5 text-[11px] text-white shadow">
                  <div className="font-semibold">{ms(p.latency)}</div>
                  <div className="text-slate-300">
                    {new Date(p.t).toLocaleString('en-GB')} · {p.status}
                  </div>
                  <div className="mt-0.5 truncate text-slate-300">{p.preview}</div>
                </div>
              )
            }}
          />
          <Scatter data={points} fill={SERIES_1} stroke="#ffffff" strokeWidth={2} shape="circle" isAnimationActive={false} />
        </ScatterChart>
      </ResponsiveContainer>
    </div>
  )
}
