'use client'

import { useEffect, useRef, useState, type MutableRefObject } from 'react'

export type MarketPoint = { ms: number; price: number }
export const MAX_POINTS = 32768

export default function TickChart({ points }: { points: MutableRefObject<MarketPoint[]> }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const [windowMs, setWindowMs] = useState(30000)
  const [paused, setPaused] = useState(false)
  const frozen = useRef<{ now: number; points: MarketPoint[] } | null>(null)
  useEffect(() => {
    const node = canvas.current
    const ctx = node?.getContext('2d')
    if (!node || !ctx) return
    let frame = 0, width = 0, height = 0
    let fg = '', grid = '', line = ''
    const theme = () => {
      const style = getComputedStyle(node)
      fg = style.getPropertyValue('--text-2').trim() || '#64748b'
      grid = style.getPropertyValue('--border-1').trim() || '#cbd5e1'
      line = style.getPropertyValue('--accent').trim() || '#2563eb'
    }
    theme()
    const draw = () => {
      ctx.clearRect(0, 0, width, height)
      if (width < 100 || height < 60) return
      const end = frozen.current?.now ?? Date.now()
      const start = end - windowMs
      const source = frozen.current?.points ?? points.current
      const data: MarketPoint[] = []
      let low = Infinity, high = -Infinity
      for (let i = source.length - 1; i >= 0; i--) {
        const point = source[i]
        if (point.ms < start) break
        if (point.ms > end) continue
        low = Math.min(low, point.price); high = Math.max(high, point.price)
        data.push(point)
      }
      ctx.font = '11px system-ui'; ctx.fillStyle = fg
      if (!data.length) {
        delete node.dataset.lastMarketMs; node.dataset.visiblePoints = '0'
        ctx.fillText('No market events in this window', 12, 22); return
      }
      const pad = Math.max((high - low) * 0.1, high * .0002)
      low -= pad; high += pad
      const right = width - 74, bottom = height - 24
      const x = (ms: number) => 8 + (right - 8) * (ms - start) / windowMs
      const y = (price: number) => bottom - (bottom - 12) * (price - low) / (high - low)
      const fmt = (n: number) => n.toLocaleString('en', { maximumFractionDigits: 8 })
      ctx.strokeStyle = grid; ctx.lineWidth = 1
      for (let i = 0; i <= 3; i++) {
        const p = low + (high - low) * i / 3
        ctx.beginPath(); ctx.moveTo(8, y(p)); ctx.lineTo(right, y(p)); ctx.stroke()
        ctx.fillText(fmt(p), right + 4, y(p) + 3)
      }
      ctx.strokeStyle = line; ctx.fillStyle = line; ctx.lineWidth = 1.5; ctx.beginPath()
      for (let i = data.length - 1; i >= 0; i--) {
        const p = data[i]
        if (i === data.length - 1) ctx.moveTo(x(p.ms), y(p.price)); else ctx.lineTo(x(p.ms), y(p.price))
      }
      ctx.stroke()
      const newest = data[0]
      ctx.beginPath(); ctx.arc(x(newest.ms), y(newest.price), 3, 0, Math.PI * 2); ctx.fill()
      ctx.fillStyle = fg
      ctx.fillText(new Date(start).toLocaleTimeString(), 8, height - 7)
      ctx.textAlign = 'right'; ctx.fillText(new Date(end).toLocaleTimeString(), right, height - 7); ctx.textAlign = 'left'
      node.dataset.lastMarketMs = String(newest.ms)
      node.dataset.visiblePoints = String(data.length)
    }
    const loop = () => { draw(); frame = requestAnimationFrame(loop) }
    const sync = () => {
      cancelAnimationFrame(frame)
      if (!document.hidden) {
        draw()
        if (!paused) frame = requestAnimationFrame(loop)
      }
    }
    const resize = new ResizeObserver(([entry]) => {
      width = entry.contentRect.width; height = entry.contentRect.height
      const ratio = Math.min(devicePixelRatio || 1, 2)
      node.width = Math.round(width * ratio); node.height = Math.round(height * ratio)
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0); sync()
    })
    resize.observe(node)
    const themes = new MutationObserver(() => { theme(); sync() })
    themes.observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'data-theme'] })
    document.addEventListener('visibilitychange', sync)
    sync()
    return () => { cancelAnimationFrame(frame); resize.disconnect(); themes.disconnect(); document.removeEventListener('visibilitychange', sync) }
  }, [paused, points, windowMs])
  return <section aria-label="Rolling market events">
    <div className="flex gap-2 items-center text-xs py-2">
      <label>Window <select className="input-field" value={windowMs} onChange={e => setWindowMs(Number(e.target.value))}>
        <option value={10000}>10s</option><option value={30000}>30s</option><option value={60000}>1m</option><option value={300000}>5m</option>
      </select></label>
      <button className="btn btn-secondary" onClick={() => {
        frozen.current = paused ? null : { now: Date.now(), points: points.current.slice() }; setPaused(!paused)
      }}>{paused ? 'Resume live view' : 'Pause live view'}</button>
      <span className="text-[var(--text-3)]">Observed market prices · quote samples are not trades</span>
    </div>
    <canvas ref={canvas} className="w-full block" style={{ height: 260 }} aria-label="Observed market prices on a millisecond time axis" role="img" />
  </section>
}
