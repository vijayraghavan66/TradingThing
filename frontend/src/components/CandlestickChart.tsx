"use client"

import { applyTick, bucketStart, normalizeTime, type Candle } from '@/lib/candles'
import { useEffect, useRef, useState, useMemo, useCallback } from 'react'
import { createChart, ColorType, IChartApi, ISeriesApi, Time, LineStyle } from 'lightweight-charts'
import { getHistoricalData } from '@/lib/api'
import { useTheme } from 'next-themes'
import { clsx } from 'clsx'
import TickChart, { type MarketPoint, MAX_POINTS } from './TickChart'

interface CandlestickChartProps {
  symbol?: string
  period?: string
  interval?: string
}

const CHART_COLORS = {
  dark: {
    bg: '#1c1e1b', text: '#a0a698', grid: '#30332d', border: '#484c42',
    up: '#79c7a3', down: '#f3949c', volUp: 'rgba(121,199,163,0.26)', volDown: 'rgba(243,148,156,0.26)',
    markerBuy: '#79c7a3', markerSell: '#f3949c', tickLine: '#a7c9b6',
  },
  light: {
    bg: '#fdfdfb', text: '#60635a', grid: '#ecece7', border: '#c9c8c0',
    up: '#166349', down: '#a72e3b', volUp: 'rgba(22,99,73,0.23)', volDown: 'rgba(167,46,59,0.23)',
    markerBuy: '#166349', markerSell: '#a72e3b', tickLine: '#355749',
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
  const markerSeriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const tickPoints = useRef<MarketPoint[]>([])
  useEffect(() => { tickPoints.current = [] }, [symbol])
  const lastTickTimeRef = useRef(0)
  const tickQueueRef = useRef<PendingTick | null>(null)
  const rafIdRef = useRef<number | null>(null)
  const animIdRef = useRef<number | null>(null)
  const lastCandleRef = useRef<Candle | null>(null)
  const liveBufferRef = useRef<any[]>([])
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

  const apiUrl = process.env.NEXT_PUBLIC_API_URL || '/api'

  const dedupeCandles = useCallback((data: any[]) => {
    const seen = new Set<number>()
    return data.filter((d: any) => {
      const t = normalizeTime(d.timestamp)
      if (t === null || !isFinite(d.close) || seen.has(t)) return false
      seen.add(t)
      return true
    }).sort((a: any, b: any) => (normalizeTime(a.timestamp) as number) - (normalizeTime(b.timestamp) as number))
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
  const normaliseTime = useCallback((ts: unknown): number | null => normalizeTime(ts), [])

  // rAF-tick flusher — aggregates ticks, updates once per frame
  const flushTick = useCallback(() => {
    const tick = tickQueueRef.current
    tickQueueRef.current = null
    rafIdRef.current = null
    if (!tick || !candleSeriesRef.current) return

    const price = tick.price
    const normTs = normaliseTime(tick.timestamp)
    if (normTs === null || normTs < lastTickTimeRef.current || !Number.isFinite(price) || price <= 0) return
    lastTickTimeRef.current = normTs
    setLastPrice(price)
    if (tick.source) setDataSource(tick.source)
    if (normTs !== null && !isNaN(normTs)) {
      setLastUpdate(new Date(normTs * 1000).toISOString())
    }

    // Latency: browser receipt to render
    const now = performance.now()
    const sw = (tick as any).send_wall_ms
    if (sw) setIngestLatencyMs(Number((Date.now() - sw).toFixed(1))) // backend send -> browser receipt (same wall clock, localhost)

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
      const owner = chartRef.current
      const animatePriceLine = () => {
        if (chartRef.current !== owner || document.hidden) { animIdRef.current = null; return }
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

    // ---- Authoritative candle update: exchange time -> timeframe bucket (see lib/candles) ----
    const series = candleSeriesRef.current
    const lastC = lastCandleRef.current
    const evSec = normTs
    const next = applyTick(lastC, price, evSec, chartInterval, isCrypto)
    if (!next) return
    lastCandleRef.current = next
    // Authoritative values are committed immediately; only the price LINE is visually tweened above.
    series.update(next as any)
  }, [chartInterval, isCrypto, normaliseTime])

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
    lastCandleRef.current = null
    lastTickTimeRef.current = 0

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

    const mSeries = candleSeries
    markerSeriesRef.current = mSeries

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

    const controller = new AbortController()
    const load = async () => {
      setLoading(true); setError('')
      try {
        const data = await getHistoricalData(symbol, chartPeriod, chartInterval)
        if (controller.signal.aborted) return
        setDataSource(data.source || 'unknown')
        if (data.data?.length) {
          const unique = dedupeCandles(data.data)
          const hist: Candle[] = unique.map((d: any) => ({
            time: bucketStart(normalizeTime(d.timestamp) as number, chartInterval, isCrypto),
            open: d.open, high: d.high, low: d.low, close: d.close,
          }))
          // merge any live candle already built (historical response must never overwrite newer live data)
          const live = lastCandleRef.current
          const merged = hist.filter(c => !live || c.time < live.time)
          if (live) merged.push(live)
          candleSeries.setData(merged as any)
          lastCandleRef.current = merged[merged.length - 1]
          volumeSeries.setData(unique.map((d: any) => ({
            time: bucketStart(normalizeTime(d.timestamp) as number, chartInterval, isCrypto) as Time,
            value: d.volume,
            color: d.close >= d.open ? colors.volUp : colors.volDown,
          })))
          setLastPrice(unique[unique.length - 1].close)
          chart.timeScale().fitContent()
        }
        // trade markers
        try {
          const tr = await fetch(`${apiUrl}/${isCrypto ? "crypto" : "analytics"}/trades?symbol=${encodeURIComponent(symbol)}`, { signal: controller.signal })
          if (!tr.ok) throw new Error(`Trade history HTTP ${tr.status}`)
          const td = await tr.json(); const trades = td?.trades || []
          if (controller.signal.aborted) return
          const st = Array.isArray(trades) ? trades.filter((t: any) => t.symbol === symbol) : []
          const available = new Set(candleSeries.data().map(bar => bar.time))
          const markers = st.flatMap((t: any) => {
            const executionTime = t.filled_at || t.timestamp
            // Older persisted NSE fills are stored as naive UTC, not browser-local time.
            const stamp = normalizeTime(typeof executionTime === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?$/.test(executionTime)
              ? `${executionTime}Z` : executionTime)
            if (stamp == null) return []
            const time = bucketStart(stamp, chartInterval, isCrypto) as Time
            if (!available.has(time)) return []
            return [{
              time,
              position: (t.side === 'buy' ? 'belowBar' : 'aboveBar') as 'belowBar' | 'aboveBar',
              color: t.side === 'buy' ? colors.markerBuy : colors.markerSell,
              shape: (t.side === 'buy' ? 'arrowUp' : 'arrowDown') as 'arrowUp' | 'arrowDown',
              text: `${t.side?.toUpperCase() || ''} ${t.quantity || ''}`, size: 2,
            }]
          }).sort((a: any, b: any) => Number(a.time) - Number(b.time))
          mSeries.setMarkers(markers)
          if (chartContainerRef.current) {
            chartContainerRef.current.dataset.buyMarkers = String(markers.filter((m: any) => m.shape === 'arrowUp').length)
            chartContainerRef.current.dataset.sellMarkers = String(markers.filter((m: any) => m.shape === 'arrowDown').length)
          }
        } catch (err) { if (!controller.signal.aborted) console.error('trade marker load failed', err) }
      } catch (e: any) { if (!controller.signal.aborted) setError(e.message || 'Failed') }
      finally { if (!controller.signal.aborted) setLoading(false) }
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

    return () => {
      controller.abort()
      ro.disconnect()
      for (const id of [rafIdRef.current, animIdRef.current]) if (id !== null) cancelAnimationFrame(id)
      rafIdRef.current = animIdRef.current = null
      tickQueueRef.current = null
      candleSeriesRef.current = markerSeriesRef.current = null
      volumeSeriesRef.current = null
      chartRef.current = null
      chart.remove()
    }
  }, [symbol, chartPeriod, chartInterval, chartKey])  // colors NOT in deps — handled below

  // Tick-line visibility — apply immediately without rebuild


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
    let retry: ReturnType<typeof setTimeout> | undefined
    const connect = () => {
      if (stopped || document.hidden || esRef.current) return
      const es = new EventSource(`${apiUrl}/system/price-stream?symbols=${encodeURIComponent(symbol)}`)
      esRef.current = es
      es.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data)
          if (data.heartbeat) return
          const tick = data[symbol]
          const price = Number(tick?.last_price)
          const seconds = normalizeTime(tick?.timestamp)
          if (!Number.isFinite(price) || price <= 0 || seconds == null) return
          const ms = seconds * 1000
          const points = tickPoints.current
          const last = points[points.length - 1]
          if (!last || ms >= last.ms) {
            if (!last || ms !== last.ms || price !== last.price) points.push({ ms, price })
            if (points.length > MAX_POINTS) points.splice(0, MAX_POINTS / 4)
          }
          enqueueTick({ price: tick.last_price, timestamp: tick.timestamp, source: tick.source, provider_ts: tick.provider_ts, ingest_ts: tick.ingest_ts, send_wall_ms: tick.send_wall_ms } as any)
        } catch (err) { console.error('price-stream message error', err) }
      }
      es.onerror = () => {
        es.close(); esRef.current = null
        if (!stopped) retry = setTimeout(connect, 5000)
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
      clearTimeout(retry)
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
            aria-label="Tick view" aria-pressed={showTickLine}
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
      {showTickLine && <TickChart key={symbol} points={tickPoints} />}
      <div ref={chartContainerRef} className="relative w-full" style={{ minHeight: '420px' }}>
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
