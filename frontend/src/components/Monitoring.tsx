"use client"

import { useState, useEffect, useRef, useCallback } from "react"
import { Card, CardHeader, CardContent } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { StatusDot } from "@/components/ui/status-dot"
import {
  Activity, Cpu, MemoryStick as Memory, Radio, Brain,
  BarChart3, Zap, Clock, Play, Square, Search,
  AlertTriangle, CheckCircle2, XCircle, Wifi, WifiOff
} from "lucide-react"
import clsx from "clsx"

/* ------------------------------------------------------------------ */
/* Types                                                              */
/* ------------------------------------------------------------------ */
interface SchedulerInfo {
  scheduler_state: string
  autonomous_enabled: boolean
  crypto_autonomous_enabled: boolean
  trader_running: boolean
  trader_scan_count: number
  trader_trades_placed: number
  crypto_trader: {
    running: boolean; scan_count: number; last_scan: string | null
    watched_symbols: string[]; ws_connected: boolean; ws_message_count: number
    stale: boolean; trades_placed: number
  }
  uptime_seconds: number
  keep_awake: boolean
  data_mode: string
}

interface SystemStatus {
  scheduler: SchedulerInfo
  upstox: { token_configured: boolean; auth_valid: boolean; ws_connected: boolean; stale: boolean }
  crypto_ws: { connected: boolean; message_count: number; stale: boolean }
  cpu_pct: number | null
  mem_mb: number | null
  ollama_available: boolean
  market: { status: string; is_open: boolean }
  health: string
}

interface LogEntry {
  t: string
  cat: string
  d: Record<string, any>
}

/* ------------------------------------------------------------------ */
/* Component                                                          */
/* ------------------------------------------------------------------ */
export default function Monitoring() {
  const [sys, setSys] = useState<SystemStatus | null>(null)
  const [logs, setLogs] = useState<LogEntry[]>([])
  const [logFilter, setLogFilter] = useState("")
  const [catFilter, setCatFilter] = useState("")
  const logsEndRef = useRef<HTMLDivElement>(null)
  const apiUrl = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8001/api"

  // Fetch full system status on interval
  const fetchStatus = useCallback(async () => {
    try {
      const r = await fetch(`${apiUrl}/system/status`)
      setSys(await r.json())
    } catch (_) { /* SSE will keep live events flowing */ }
  }, [apiUrl])

  useEffect(() => {
    fetchStatus()
    const i = setInterval(fetchStatus, 5000)
    return () => clearInterval(i)
  }, [fetchStatus])

  // SSE event stream
  useEffect(() => {
    const es = new EventSource(`${apiUrl}/system/events`)
    es.onmessage = (ev) => {
      try {
        const d: LogEntry = JSON.parse(ev.data)
        setLogs(prev => {
          const next = [...prev, d]
          // Keep last 200 entries
          return next.length > 200 ? next.slice(-200) : next
        })
      } catch (_) {}
    }
    es.onerror = () => { /* auto-reconnect by browser */ }
    return () => es.close()
  }, [apiUrl])

  // Toggle controls
  const toggleCrypto = async () => {
    await fetch(`${apiUrl}/crypto/auto-trader/toggle`, { method: "POST" })
    setTimeout(fetchStatus, 500)
  }
  const toggleEquities = async () => {
    await fetch(`${apiUrl}/auto-trader/toggle`, { method: "POST" })
    setTimeout(fetchStatus, 500)
  }

  const filteredLogs = logs.filter(l => {
    if (catFilter && l.cat !== catFilter) return false
    if (logFilter) {
      const txt = JSON.stringify(l.d).toLowerCase()
      if (!txt.includes(logFilter.toLowerCase())) return false
    }
    return true
  })

  const s = sys?.scheduler
  const c = s?.crypto_trader

  return (
    <div className="space-y-4">
      {/* ---- Top KPI strip ---- */}
      <div className="grid grid-cols-2 lg:grid-cols-6 gap-3">
        <Kpi label="Scheduler" value={s?.scheduler_state ?? "—"}
             status={s?.scheduler_state === "idle" ? "off" : "ok"} />
        <Kpi label="Equities" value={s?.autonomous_enabled ? "AUTO" : "OFF"}
             status={s?.autonomous_enabled ? "ok" : "off"} />
        <Kpi label="Crypto" value={s?.crypto_autonomous_enabled ? "AUTO" : "OFF"}
             status={s?.crypto_autonomous_enabled ? "ok" : "off"} />
        <Kpi label="CPU" value={sys?.cpu_pct != null ? `${sys.cpu_pct}%` : "—"}
             status={sys?.cpu_pct != null && sys.cpu_pct < 50 ? "ok" : "warn"} />
        <Kpi label="Memory" value={sys?.mem_mb != null ? `${sys.mem_mb.toFixed(0)} MB` : "—"}
             status={sys?.mem_mb != null && sys.mem_mb < 2000 ? "ok" : "warn"} />
        <Kpi label="Uptime" value={s?.uptime_seconds != null ? fmtUptime(s.uptime_seconds) : "—"} status="ok" />
      </div>

      {/* ---- Engine status cards ---- */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* Equities Engine */}
        <Card>
          <CardHeader>
            <h2 className="text-sm font-semibold flex items-center gap-2">
              <BarChart3 size={16} /> NSE Equities Engine
            </h2>
            <div className="flex items-center gap-2">
              <StatusDot status={s?.trader_running ? "ok" : "off"} pulse={s?.trader_running} />
              <Button
                variant={s?.autonomous_enabled ? "danger" : "secondary"}
                size="sm"
                onClick={toggleEquities}
              >
                {s?.autonomous_enabled ? <Square size={14} /> : <Play size={14} />}
                {s?.autonomous_enabled ? "Stop" : "Enable"}
              </Button>
            </div>
          </CardHeader>
          <CardContent>
            <div className="grid grid-cols-2 gap-2 text-xs">
              <Row label="Status" value={s?.trader_running ? "Scanning" : (s?.scheduler_state ?? "—")} />
              <Row label="Scan count" value={String(s?.trader_scan_count ?? 0)} />
              <Row label="Trades placed" value={String(s?.trader_trades_placed ?? 0)} />
              <Row label="Market" value={sys?.market?.is_open ? "Open" : "Closed"}
                   cls={sys?.market?.is_open ? "text-[var(--profit)]" : "text-[var(--text-3)]"} />
              <Row label="Upstox" value={sys?.upstox?.auth_valid ? "Auth OK" : "Offline"}
                   cls={sys?.upstox?.auth_valid ? "text-[var(--profit)]" : "text-[var(--loss)]"} />
              <Row label="WS" value={sys?.upstox?.ws_connected ? "Connected" : "REST"} />
              <Row label="Stale" value={sys?.upstox?.stale ? "YES ⚠️" : "No"}
                   cls={sys?.upstox?.stale ? "text-[var(--loss)]" : "text-[var(--profit)]"} />
            </div>
          </CardContent>
        </Card>

        {/* Crypto Engine */}
        <Card>
          <CardHeader>
            <h2 className="text-sm font-semibold flex items-center gap-2">
              <Radio size={16} /> Crypto Engine (Kraken)
            </h2>
            <div className="flex items-center gap-2">
              <StatusDot status={c?.running ? "ok" : "off"} pulse={c?.running} />
              <Button
                variant={s?.crypto_autonomous_enabled ? "danger" : "secondary"}
                size="sm"
                onClick={toggleCrypto}
              >
                {s?.crypto_autonomous_enabled ? <Square size={14} /> : <Play size={14} />}
                {s?.crypto_autonomous_enabled ? "Stop" : "Enable"}
              </Button>
            </div>
          </CardHeader>
          <CardContent>
            <div className="grid grid-cols-2 gap-2 text-xs">
              <Row label="Status" value={c?.running ? "Scanning" : "Stopped"}
                   cls={c?.running ? "text-[var(--profit)]" : "text-[var(--text-3)]"} />
              <Row label="Scan count" value={String(c?.scan_count ?? 0)} />
              <Row label="Trades" value={String(c?.trades_placed ?? 0)} />
              <Row label="Last scan" value={c?.last_scan ? new Date(c.last_scan).toLocaleTimeString() : "—"} />
              <Row label="WS messages" value={String(c?.ws_message_count ?? 0)} />
              <Row label="WS status" value={c?.ws_connected ? "Connected" : "Disconnected"}
                   cls={c?.ws_connected ? "text-[var(--profit)]" : "text-[var(--loss)]"} />
              <Row label="Stale" value={c?.stale ? "YES ⚠️" : "No"}
                   cls={c?.stale ? "text-[var(--loss)]" : "text-[var(--profit)]"} />
            </div>
          </CardContent>
        </Card>
      </div>

      {/* ---- Service Status ---- */}
      <Card>
        <CardHeader>
          <h2 className="text-sm font-semibold flex items-center gap-2"><Activity size={16} /> Services</h2>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
            <ServiceBadge label="Backend API" ok />
            <ServiceBadge label="Ollama" ok={sys?.ollama_available === true} />
            <ServiceBadge label="Upstox Auth" ok={sys?.upstox?.auth_valid === true} />
            <ServiceBadge label="Upstox WS" ok={sys?.upstox?.ws_connected === true} />
            <ServiceBadge label="Kraken WS" ok={sys?.crypto_ws?.connected === true} />
            <ServiceBadge label="Scheduler" ok={s?.scheduler_state !== "idle" || true} />
            <ServiceBadge label="Keep-Awake" ok={s?.keep_awake === true} />
            <ServiceBadge label="Market" value={sys?.market?.status} ok={sys?.market?.is_open} />
          </div>
        </CardContent>
      </Card>

      {/* ---- Live Log Stream ---- */}
      <Card>
        <CardHeader>
          <h2 className="text-sm font-semibold flex items-center gap-2"><Zap size={16} /> Live Activity</h2>
          <div className="flex items-center gap-2">
            <input
              className="input text-xs py-1 px-2 w-32"
              placeholder="Filter…"
              value={logFilter}
              onChange={e => setLogFilter(e.target.value)}
            />
            <select
              className="input text-xs py-1 px-2 w-28"
              value={catFilter}
              onChange={e => setCatFilter(e.target.value)}
            >
              <option value="">All</option>
              <option value="scan">Scan</option>
              <option value="ai">AI</option>
              <option value="signal">Signals</option>
              <option value="execution">Exec</option>
              <option value="ws">WS</option>
              <option value="connection">Conn</option>
              <option value="system">System</option>
            </select>
            <span className="text-xs text-[var(--text-3)]">{filteredLogs.length}/{logs.length}</span>
          </div>
        </CardHeader>
        <CardContent>
          <div className="max-h-[420px] overflow-auto space-y-1 font-mono text-xs">
            {filteredLogs.length === 0 && (
              <p className="text-center text-[var(--text-3)] py-8">Waiting for events…</p>
            )}
            {filteredLogs.map((entry, i) => (
              <LogLine key={i} entry={entry} />
            ))}
            <div ref={logsEndRef} />
          </div>
        </CardContent>
      </Card>
    </div>
  )
}

/* ------------------------------------------------------------------ */
/* Sub-components                                                     */
/* ------------------------------------------------------------------ */
function Kpi({ label, value, status }: { label: string; value: string; status: "ok" | "warn" | "err" | "off" }) {
  return (
    <div className="p-3 rounded-lg bg-[var(--surface-2)] border border-[var(--border-1)]">
      <div className="flex items-center justify-between mb-1">
        <span className="text-xs text-[var(--text-3)]">{label}</span>
        <StatusDot status={status} />
      </div>
      <div className="text-sm font-semibold tabular-nums text-[var(--text-1)]">{value}</div>
    </div>
  )
}

function Row({ label, value, cls }: { label: string; value?: string; cls?: string }) {
  return (
    <div className="flex justify-between py-1">
      <span className="text-[var(--text-3)]">{label}</span>
      <span className={clsx("font-medium tabular-nums", cls)}>{value}</span>
    </div>
  )
}

function ServiceBadge({ label, ok, value }: { label: string; ok?: boolean; value?: string }) {
  return (
    <div className={clsx(
      "flex items-center gap-2 px-3 py-2 rounded-md text-xs",
      ok ? "bg-[var(--profit)]/5 border border-[var(--profit)]/20" : "bg-[var(--surface-2)] border border-[var(--border-1)]"
    )}>
      {ok ? <CheckCircle2 size={12} className="text-[var(--profit)]" /> : <XCircle size={12} className="text-[var(--text-3)]" />}
      <span className="text-[var(--text-2)]">{label}</span>
      {value && <span className="ml-auto text-[var(--text-1)]">{value}</span>}
    </div>
  )
}

function LogLine({ entry }: { entry: LogEntry }) {
  const catColor: Record<string, string> = {
    scan: "text-[var(--accent)]",
    ai: "text-[var(--warning)]",
    signal: "text-[var(--profit)]",
    execution: "text-[var(--loss)]",
    ws: "text-[var(--accent)]",
    connection: "text-[var(--accent-muted)]",
    system: "text-[var(--text-3)]",
    heartbeat: "text-[var(--text-3)] opacity-40",
    log: "text-[var(--text-3)]",
  }
  const icon: Record<string, string> = {
    scan: "🔍", ai: "🧠", signal: "📊", execution: "💸",
    ws: "📡", connection: "🔌", system: "⚙️", heartbeat: "·", log: "📝",
  }

  const d = entry.d
  const time = entry.t?.slice(11, 19) || ""
  const cat = entry.cat

  // Build a readable one-liner per category
  let desc = ""
  switch (cat) {
    case "scan":
      desc = `[${d.market?.toUpperCase()}] Scan #${d.scan} — ${d.symbols}syms, ${d.signals} signals in ${d.duration_ms}ms`
      break
    case "ai":
      desc = `${d.symbol}: ${d.signal?.toUpperCase()} (${d.confidence}%) — ${d.model || "AI"} — ${d.reasoning?.slice(0, 100) || ""}`
      break
    case "signal":
      desc = `${d.symbol} ${d.strategy}: ${d.signal?.toUpperCase()} (${d.confidence}%)`
      break
    case "execution":
      desc = `${d.market?.toUpperCase()} ${d.side?.toUpperCase()} ${d.qty} ${d.symbol} @ ${d.price} — ${d.success ? "FILLED" : "REJECTED"} ${d.pnl != null ? `P&L=${d.pnl}` : ""}`
      break
    case "ws":
      desc = `${d.market?.toUpperCase()} WS: ${d.msg_count} msgs`
      break
    case "connection":
      desc = `${d.component}: ${d.status} — ${d.detail || ""}`
      break
    case "system":
      desc = `Health — uptime=${fmtUptime(d.uptime || 0)}`
      break
    case "heartbeat":
      desc = ""
      break
    default:
      desc = JSON.stringify(d)
  }

  if (cat === "heartbeat") return null

  return (
    <div className="flex items-start gap-2 py-0.5 hover:bg-[var(--surface-3)] px-1 rounded">
      <span className="text-[var(--text-3)] shrink-0 w-16 tabular-nums">{time}</span>
      <span className={clsx("shrink-0", catColor[cat] || "text-[var(--text-3)]")}>
        {icon[cat] || "·"} {cat}
      </span>
      <span className="text-[var(--text-2)] break-all">{desc}</span>
    </div>
  )
}

function fmtUptime(s: number): string {
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  if (h > 0) return `${h}h ${m}m`
  return `${m}m`
}
