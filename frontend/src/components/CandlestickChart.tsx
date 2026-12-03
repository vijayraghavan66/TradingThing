"use client"

import { useEffect, useRef, useState, useMemo, useCallback } from 'react'
import { createChart, ColorType, IChartApi, ISeriesApi, Time, LineStyle } from 'lightweight-charts'
import { getHistoricalData } from '@/lib/api'
import { useTheme } from 'next-themes'
import { clsx } from 'clsx'

interface CandlestickChartProps {
  symbol?: string
  period?: string
  interval?: string
}

const CHART_COLORS = {
  dark: {
    bg: '#0f172a', text: '#94a3b8', grid: '#1e293b', border: '#334155',
    up: '#22c55e', down: '#ef4444', volUp: 'rgba(34,197,94,0.3)', volDown: 'rgba(239,68,68,0.3)',
    markerBuy: '#22c55e', markerSell: '#ef4444', tickLine: '#3b82f6',
  },
  light: {
    bg: '#ffffff', text: '#64748b', grid: '#f1f5f9', border: '#e2e8f0',
    up: '#16a34a', down: '#dc2626', volUp: 'rgba(22,163,74,0.25)', volDown: 'rgba(220,38,38,0.25)',
    markerBuy: '#16a34a', markerSell: '#dc2626', tickLine: '#2563eb',
  },
}

const TIMEFRAMES_NSE = [
  { label: '1m', period: '1d', interval: '1m' },
  { label: '5m', period: '5d', interval: '5m' },
  { label: '15m', period: '5d', interval: '15m' },
  { label: '1H', period: '5d', interval: '1h' },
  { label: '1D', period: '1mo', interval: '1d' },
  { label: '1W', period: '6mo', interval: '1wk' },
]
const TIMEFRAMES_CRYPTO = [
  { label: '1m', period: '1d', interval: '1m' },
  { label: '5m', period: '5d', interval: '5m' },
  { label: '15m', period: '5d', interval: '15m' },
  { label: '1H', period: '5d', interval: '1h' },
  { label: '4H', period: '30d', interval: '4h' },
  { label: '1D', period: '3mo', interval: '1d' },
  { label: '1W', period: '6mo', interval: '1wk' },
]

interface PendingTick { price: number; timestamp: string; source?: string; provider_ts?: number; ingest_ts?: number }

// Tick-for-tick line-series data: all incoming ticks stored in a ring buffer
const TICK_MAX = 500
const TICK_BUFFER_SECONDS = 300 // rolling window for the tick-by-tick line

export default function CandlestickChart({
  symbol = 'RELIANCE.NS',
  period = '1mo',
  interval = '1d',
}: CandlestickChartProps) {
  const chartContainerRef = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const candleSeriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const volumeSeriesRef = useRef<ISeriesApi<'Histogram'> | null>(null)
  const markerSeriesRef = useRef<ISeriesApi<'Line'> | null>(null)
  const tickLineSeriesRef = useRef<ISeriesApi<'Line'> | null>(null)
  const tickQueueRef = useRef<PendingTick | null>(null)
  const rafIdRef = useRef<number | null>(null)
  const animIdRef = useRef<number | null>(null)
  const esRef = useRef<EventSource | null>(null)
  const [loading, setLoading] = useState(true)
  const [dataSource, setDataSource] = useState('')
  const [error, setError] = useState('')
  const [lastPrice, setLastPrice] = useState<number | null>(null)
  const [lastUpdate, setLastUpdate] = useState<string>('')
  const [selectedTF, setSelectedTF] = useState<string>('1D')
  const [chartPeriod, setChartPeriod] = useState(period || '1mo')
  const [chartInterval, setChartInterval] = useState(interval || '1d')
  const [showVolume, setShowVolume] = useState(true)
  const [showTickLine, setShowTickLine] = useState(false)
  const [chartKey, setChartKey] = useState(0)
  const [tickCount, setTickCount] = useState(0)
  const [ingestLatencyMs, setIngestLatencyMs] = useState<number | null>(null)
  const [tps, setTps] = useState(0)
  const tickTimesRef = useRef<number[]>([])
  const { resolvedTheme } = useTheme()

  const isCrypto = symbol.includes('USD')
  const timeframes = isCrypto ? TIMEFRAMES_CRYPTO : TIMEFRAMES_NSE

  const colors = useMemo(
    () => resolvedTheme === 'light' ? CHART_COLORS.light : CHART_COLORS.dark,
    [resolvedTheme]
  )

  const apiUrl = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8001/api'

  const dedupeCandles = useCallback((data: any[]) => {
    const seen = new Set<number>()
    return data.filter((d: any) => {
      const t = Math.floor(new Date(d.timestamp).getTime() / 1000)
      if (seen.has(t)) return false
      seen.add(t)
      return true
    }).sort((a: any, b: any) =>
      new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime()
    )
  }, [])

  const sourceLabel = useMemo(() => {
    if (!dataSource) return 'unknown'
    if (dataSource.includes('upstox')) return 'Upstox V3'
    if (dataSource.includes('kraken')) return 'Kraken'
    if (dataSource === 'yfinance') return 'Yahoo Finance'
    return dataSource
  }, [dataSource])

  const currency = isCrypto ? '$' : '\u20B9'

  // ---- helper: normalise a provider timestamp to a UTC Unix second ----
  const normaliseTime = useCallback((ts: string | number | undefined): number | null => {
    if (ts === undefined || ts === null) return null
    if (typeof ts === 'number') {
      // If it looks like milliseconds (> 1e12) convert to seconds
      return ts > 1e12 ? Math.floor(ts / 1000) : Math.floor(ts)
    }
    // ISO string
    const d = new Date(ts)
    if (!isNaN(d.getTime())) return Math.floor(d.getTime() / 1000)
    // numeric string
    const n = Number(ts)
    if (!isNaN(n)) return n > 1e12 ? Math.floor(n / 1000) : Math.floor(n)
    return null
  }, [])

  // ---- helper: compute the correct timeframe-aligned bucket boundary ----
  const bucketTime = useCallback((unixSec: number, tf: string, lastCandleTime: number): number => {
    if (tf === '1d' || tf === '1wk') {
      const d = new Date(unixSec * 1000)
      return Math.floor(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()) / 1000)
    }
    // Intraday: align to the interval boundary from midnight UTC
    const intervalSec = (() => {
      const m = /(\d+)(\w+)/.exec(tf)
      if (!m) return 3600
      const n = parseInt(m[1], 10); const u = m[2]
      switch (u) { case 'm': return n * 60; case 'h': return n * 3600; default: return 3600 }
    })()
    const dayStart = Math.floor(new Date(unixSec * 1000).setUTCHours(0, 0, 0, 0) / 1000)
    const offset = (unixSec - dayStart) % intervalSec
    const aligned = unixSec - offset
    // If aligned < lastCandleTime and the gap exceeds intervalSec, it's a new candle
    if (aligned <= lastCandleTime && (unixSec - lastCandleTime) >= intervalSec) {
      return aligned + intervalSec
    }
    return aligned
  }, [])

  // rAF-tick flusher — aggregates ticks, updates once per frame
  const flushTick = useCallback(() => {
    const tick = tickQueueRef.current
    tickQueueRef.current = null
    rafIdRef.current = null
    if (!tick || !candleSeriesRef.current) return

    const price = tick.price
    setLastPrice(price)
    if (tick.source) setDataSource(tick.source)
    const normTs = normaliseTime(tick.timestamp)
    if (normTs !== null && !isNaN(normTs)) {
      setLastUpdate(new Date(normTs * 1000).toISOString())
    }

    // Latency: browser receipt to render
    const now = performance.now()
    if (tick.provider_ts && tick.ingest_ts) {
      setIngestLatencyMs(Number(((tick.ingest_ts - tick.provider_ts) * 1000).toFixed(2)))
    }

    // TPS tracking
    const times = tickTimesRef.current
    times.push(now)
    while (times.length > 2 && times[0] < now - 5000) times.shift()
    if (times.length >= 2 && times[times.length - 1] - times[0] > 0) {
      setTps(Number((times.length / ((times[times.length - 1] - times[0]) / 1000)).toFixed(1)))
    }
    setTickCount(t => t + 1)

    // ---- Animated price indicator (custom IPriceLine) ----
    const priceLine = (chartRef.current as any)?._priceLine as any
    if (priceLine) {
      // Cancel previous animation
      if (animIdRef.current !== null) { cancelAnimationFrame(animIdRef.current); animIdRef.current = null }
      const startP = Number(priceLine.options().price) || price
      const duration = 180
      const startTime = performance.now()
      const animatePriceLine = () => {
        const elapsed = performance.now() - startTime
        const t = Math.min(elapsed / duration, 1.0)
        const eased = 1 - Math.pow(1 - t, 3)
        priceLine.applyOptions({ price: startP + (price - startP) * eased })
        if (t < 1.0) {
          animIdRef.current = requestAnimationFrame(animatePriceLine)
        } else {
          animIdRef.current = null
        }
      }
      animIdRef.current = requestAnimationFrame(animatePriceLine)
    }

    // ---- Tick-by-tick line (uses UTC Unix time from normalised timestamp) ----
    const tickLineSeries = tickLineSeriesRef.current
    if (tickLineSeries && showTickLine && normTs !== null) {
      tickLineSeries.update({ time: normTs as Time, value: price })
    }

    // ---- Candle update (snap OHLC, animate close) ----
    const sd = candleSeriesRef.current.data() as any[]
    if (!sd || sd.length === 0) return

    const last = sd[sd.length - 1]
    const lastSec: number = typeof last?.time === 'number' ? last.time : 0
    const tickSec: number = normTs ?? Math.floor(Date.now() / 1000)

    // Determine current candle boundary based on timeframe
    const candleUnix = bucketTime(tickSec, chartInterval, lastSec)

    const isNewCandle = (() => {
      if (candleUnix > lastSec) return true
      if (candleUnix === lastSec) return false
      // candleUnix < lastSec: the aligned bucket is behind the last candle.
      // Only treat as new if the gap since the last real tick exceeds the interval.
      const gap = tickSec - lastSec
      const intervalSec = (() => {
        if (chartInterval === '1d') return 86400
        if (chartInterval === '1wk') return 604800
        const m = /(\d+)(\w+)/.exec(chartInterval)
        if (!m) return 3600
        const n = parseInt(m[1], 10); const u = m[2]
        switch (u) { case 'm': return n * 60; case 'h': return n * 3600; default: return 3600 }
      })()
      return gap >= intervalSec
    })()

    if (isNewCandle) {
      // New candle — open at previous close; historical fetch may replace later
      const prevClose = (last.close as number) || price
      const newCandle: any = {
        time: candleUnix as Time, open: prevClose, high: price, low: price, close: price,
      }
      candleSeriesRef.current.update(newCandle)
    } else {
      // Update existing candle in place — animate close only
      // Cancel previous close animation so they don't stack
      if (animIdRef.current !== null) { cancelAnimationFrame(animIdRef.current); animIdRef.current = null }
      const startClose = (last.close as number) || price
      const dur = 180
      const sT = performance.now()
      const animClose = () => {
        const e = Math.min((performance.now() - sT) / dur, 1.0)
        const eased = 1 - Math.pow(1 - e, 3)
        const interpClose = startClose + (price - startClose) * eased
        candleSeriesRef.current?.update({
          time: last.time,
          open: last.open as number,
          high: Math.max(last.high as number, price),
          low: Math.min(last.low as number, price),
          close: interpClose,
        })
        if (e < 1.0) {
          animIdRef.current = requestAnimationFrame(animClose)
        } else {
          animIdRef.current = null
        }
      }
      animIdRef.current = requestAnimationFrame(animClose)
    }
  }, [showTickLine, chartInterval, normaliseTime, bucketTime])

  const enqueueTick = useCallback((tick: PendingTick) => {
    tickQueueRef.current = tick
    if (rafIdRef.current === null) {
      rafIdRef.current = requestAnimationFrame(flushTick)
    }
  }, [flushTick])

  // ---- Main chart setup (rebuild on symbol/period/interval/theme/key) ----
  useEffect(() => {
    if (!chartContainerRef.current || chartContainerRef.current.clientWidth === 0) return
    if (chartRef.current) { chartRef.current.remove(); chartRef.current = null }

    // Reset tick state when chart rebuilds
    setTickCount(0); setTps(0); setIngestLatencyMs(null)
    tickTimesRef.current = []

    const w = chartContainerRef.current.clientWidth
    const chart = createChart(chartContainerRef.current, {
      width: w, height: 420,
      layout: { background: { type: ColorType.Solid, color: colors.bg }, textColor: colors.text },
      grid: { vertLines: { color: colors.grid }, horzLines: { color: colors.grid } },
      rightPriceScale: { borderColor: colors.border },
      timeScale: { borderColor: colors.border, timeVisible: true, secondsVisible: false },
      crosshair: {
        mode: 0,
        vertLine: { color: colors.border, width: 1, style: 2, labelBackgroundColor: colors.bg },
        horzLine: { color: colors.border, width: 1, style: 2, labelBackgroundColor: colors.bg },
      },
    })
    chartRef.current = chart

    const candleSeries = chart.addCandlestickSeries({
      upColor: colors.up, downColor: colors.down,
      borderUpColor: colors.up, borderDownColor: colors.down,
      wickUpColor: colors.up, wickDownColor: colors.down,
    })
    candleSeriesRef.current = candleSeries

    const volumeSeries = chart.addHistogramSeries({
      color: '#64748b', priceFormat: { type: 'volume' }, priceScaleId: 'volume',
    })
    volumeSeriesRef.current = volumeSeries
    chart.priceScale('volume').applyOptions({ scaleMargins: { top: 0.8, bottom: 0 } })

    const mSeries = chart.addLineSeries({ color: 'transparent', lastValueVisible: false, priceLineVisible: false })
    mSeries.setMarkers([])
    markerSeriesRef.current = mSeries

    // ---- Tick-by-tick line series (hidden by default, toggleable) ----
    const tickLine = chart.addLineSeries({
      color: colors.tickLine,
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
      visible: showTickLine,
    })
    tickLineSeriesRef.current = tickLine

    // ---- Animated price line (horizontal dashed line at latest bid/last) ----
    const priceLine = candleSeries.createPriceLine({
      price: 0,
      color: colors.tickLine,
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      axisLabelVisible: true,
      title: 'LTP',
    })
    ;(chart as any)._priceLine = priceLine

    const load = async () => {
      setLoading(true); setError('')
      try {
        const data = await getHistoricalData(symbol, chartPeriod, chartInterval)
        setDataSource(data.source || 'unknown')
        if (data.data?.length) {
          const unique = dedupeCandles(data.data)
          candleSeries.setData(unique.map((d: any) => ({
            time: Math.floor(new Date(d.timestamp).getTime() / 1000) as Time,
            open: d.open, high: d.high, low: d.low, close: d.close,
          })))
          volumeSeries.setData(unique.map((d: any) => ({
            time: Math.floor(new Date(d.timestamp).getTime() / 1000) as Time,
            value: d.volume,
            color: d.close >= d.open ? colors.volUp : colors.volDown,
          })))
          setLastPrice(unique[unique.length - 1].close)
          chart.timeScale().fitContent()
        }
        // trade markers
        try {
          const tr = await fetch(`${apiUrl}/analytics/trades?symbol=${encodeURIComponent(symbol)}`)
          const td = await tr.json(); const trades = td?.trades || []
          const st = Array.isArray(trades) ? trades.filter((t: any) => t.symbol === symbol) : []
          if (st.length) {
            mSeries.setMarkers(st.map((t: any) => ({
              time: Math.floor(new Date(t.filled_at || t.timestamp).getTime() / 1000) as Time,
              position: (t.side === 'buy' ? 'belowBar' : 'aboveBar') as 'belowBar' | 'aboveBar',
              color: t.side === 'buy' ? colors.markerBuy : colors.markerSell,
              shape: (t.side === 'buy' ? 'arrowUp' : 'arrowDown') as 'arrowUp' | 'arrowDown',
              text: `${t.side?.toUpperCase() || ''} ${t.quantity || ''}`, size: 2,
            })))
          }
        } catch (_) {}
      } catch (e: any) { setError(e.message || 'Failed') }
      finally { setLoading(false) }
    }
    load()

    // ResizeObserver for responsive sizing (no remount)
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const cw = entry.contentRect.width
        if (cw > 0 && chartRef.current) {
          chartRef.current.applyOptions({ width: cw })
        }
      }
    })
    ro.observe(chartContainerRef.current)

    return () => { ro.disconnect(); chart.remove(); chartRef.current = null }
  }, [symbol, chartPeriod, chartInterval, chartKey])  // colors NOT in deps — handled below

  // Tick-line visibility — apply immediately without rebuild
  useEffect(() => {
    tickLineSeriesRef.current?.applyOptions({ visible: showTickLine })
  }, [showTickLine])

  // Theme without rebuild — update live options only
  useEffect(() => {
    const chart = chartRef.current
    if (!chart) return
    chart.applyOptions({
      layout: { background: { type: ColorType.Solid, color: colors.bg }, textColor: colors.text },
      grid: { vertLines: { color: colors.grid }, horzLines: { color: colors.grid } },
      rightPriceScale: { borderColor: colors.border },
      timeScale: { borderColor: colors.border },
      crosshair: {
        vertLine: { color: colors.border, labelBackgroundColor: colors.bg },
        horzLine: { color: colors.border, labelBackgroundColor: colors.bg },
      },
    })
    const opts = { upColor: colors.up, downColor: colors.down, borderUpColor: colors.up, borderDownColor: colors.down, wickUpColor: colors.up, wickDownColor: colors.down }
    candleSeriesRef.current?.applyOptions(opts)
  }, [colors])

  // ---- Live SSE — requestAnimationFrame-batched, tab-aware ----
  useEffect(() => {
    let stopped = false
    const connect = () => {
      if (stopped) return
      const es = new EventSource(`${apiUrl}/system/price-stream?symbols=${encodeURIComponent(symbol)}`)
      esRef.current = es
      es.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data)
          if (data.heartbeat) return
          const tick = data[symbol]
          if (!tick?.last_price) return
          enqueueTick({ price: tick.last_price, timestamp: tick.timestamp, source: tick.source })
        } catch (_) {}
      }
      es.onerror = () => {
        es.close(); esRef.current = null
        if (!stopped) setTimeout(connect, 5000)
      }
    }
    connect()

    // Pause SSE when tab hidden; reconnect when visible
    const onVis = () => {
      if (document.hidden) {
        esRef.current?.close(); esRef.current = null
      } else if (!esRef.current) {
        connect()
      }
    }
    document.addEventListener('visibilitychange', onVis)

    return () => {
      stopped = true
      document.removeEventListener('visibilitychange', onVis)
      esRef.current?.close(); esRef.current = null
      if (rafIdRef.current !== null) { cancelAnimationFrame(rafIdRef.current); rafIdRef.current = null }
    }
  }, [symbol, apiUrl, enqueueTick])

  const switchTimeframe = useCallback((tf: { label: string; period: string; interval: string }) => {
    setSelectedTF(tf.label); setChartPeriod(tf.period); setChartInterval(tf.interval); setChartKey(k => k + 1)
  }, [])

  return (
    <div className="rounded-lg border border-[var(--border-1)] bg-[var(--surface-1)] p-4">
      <div className="flex items-center justify-between mb-3 gap-2 flex-wrap">
        <div className="flex items-center gap-2">
          <h3 className="text-sm font-semibold text-[var(--text-1)]">
            {symbol.replace('.NS', '').replace('USD', '/USD')}
          </h3>
          {lastPrice !== null && (
            <span className="text-sm tabular-nums text-[var(--text-1)] font-mono">
              {currency}{lastPrice.toFixed(2)}
            </span>
          )}
          {lastUpdate && (
            <span className="text-[10px] text-[var(--text-3)] ml-1">
              {new Date(lastUpdate).toLocaleTimeString()}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5 flex-wrap">
          <div className="flex items-center gap-0.5 bg-[var(--surface-2)] rounded-md p-0.5">
            {timeframes.map(tf => (
              <button
                key={tf.label}
                onClick={() => switchTimeframe(tf)}
                className={clsx("px-2 py-1 text-xs font-medium rounded transition-colors",
                  selectedTF === tf.label ? "bg-[var(--accent)] text-white" : "text-[var(--text-3)] hover:text-[var(--text-1)]")}
              >{tf.label}</button>
            ))}
          </div>
          <button
            onClick={() => setShowVolume(v => !v)}
            className={clsx("px-2 py-1 text-xs rounded",
              showVolume ? "bg-[var(--accent)]/10 text-[var(--accent)]" : "bg-[var(--surface-2)] text-[var(--text-3)]")}
          >V</button>
          <button
            onClick={() => setShowTickLine(v => !v)}
            className={clsx("px-2 py-1 text-xs rounded",
              showTickLine ? "bg-[var(--accent)]/10 text-[var(--accent)]" : "bg-[var(--surface-2)] text-[var(--text-3)]")}
          >T</button>
          {ingestLatencyMs !== null && (
            <span className="text-[10px] text-[var(--text-3)] tabular-nums">{ingestLatencyMs}ms</span>
          )}
          {tps > 0 && (
            <span className="text-[10px] text-[var(--text-3)] tabular-nums">{tps}/s</span>
          )}
          <span className={clsx("px-2 py-0.5 text-xs font-medium rounded-full",
            dataSource.includes('upstox') || dataSource.includes('kraken')
              ? "bg-[var(--profit)]/10 text-[var(--profit)]"
              : dataSource === 'unknown' || !dataSource
                ? "bg-[var(--warning)]/10 text-[var(--warning)]"
                : "bg-[var(--accent)]/10 text-[var(--accent)]")}>
            {sourceLabel}
          </span>
        </div>
      </div>
      <div ref={chartContainerRef} className="w-full" style={{ minHeight: '420px' }}>
        {loading && (
          <div className="absolute inset-0 z-10 flex items-center justify-center bg-[var(--surface-1)]" style={{ minHeight: '420px' }}>
            <div className="flex flex-col items-center gap-2">
              <div className="w-8 h-8 border-2 border-[var(--accent)] border-t-transparent rounded-full animate-spin" />
              <span className="text-xs text-[var(--text-3)]">Loading {symbol}...</span>
            </div>
          </div>
        )}
        {error && (
          <div className="absolute inset-0 z-10 flex items-center justify-center bg-[var(--surface-1)]" style={{ minHeight: '420px' }}>
            <span className="text-xs text-[var(--loss)]">{error}</span>
          </div>
        )}
      </div>
    </div>
  )
}
