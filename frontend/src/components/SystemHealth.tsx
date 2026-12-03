"use client"

import { useState, useEffect, useCallback } from "react"
import { Card, CardHeader, CardContent } from "@/components/ui/card"
import { StatusDot } from "@/components/ui/status-dot"
import { Activity, Server, Globe, Cpu } from "lucide-react"

export default function SystemHealth() {
  const [health, setHealth] = useState<any>(null)
  const [loading, setLoading] = useState(true)
  const apiUrl = "http://localhost:8001/api"

  const fetchHealth = useCallback(async () => {
    try {
      const [sysRes, wsRes, marketRes] = await Promise.all([
        fetch(`${apiUrl}/system-status`).then(r => r.json()).catch(() => null),
        fetch(`${apiUrl}/market/upstox/status`).then(r => r.json()).catch(() => null),
        fetch(`${apiUrl}/market/status`).then(r => r.json()).catch(() => null),
      ])
      setHealth({ system: sysRes, upstox: wsRes, market: marketRes })
    } catch (_) {} finally { setLoading(false) }
  }, [])

  useEffect(() => { fetchHealth(); const i = setInterval(fetchHealth, 10000); return () => clearInterval(i) }, [fetchHealth])

  const rows = [
    { label: "Backend API", ok: true, dot: "ok" as const },
    { label: "Ollama (llama3.2:3b)", ok: !!health?.system?.ollama_available, dot: health?.system?.ollama_available ? "ok" as const : "err" as const },
    { label: "Upstox Auth", ok: !!health?.upstox?.auth_verified, dot: health?.upstox?.auth_verified ? "ok" as const : "err" as const },
    { label: "Upstox API", ok: !!health?.upstox?.api_connected, dot: health?.upstox?.api_connected ? "ok" as const : "err" as const },
    { label: "WebSocket", ok: !!health?.upstox?.websocket_connected, dot: health?.upstox?.websocket_connected ? "ok" as const : "off" as const },
    { label: "Market Status", ok: true, dot: health?.market?.is_open ? "ok" as const : "off" as const, extra: health?.market?.status || "unknown" },
    { label: "Data Freshness", ok: !health?.upstox?.stale, dot: !health?.upstox?.stale && health?.upstox?.last_update ? "ok" as const : "warn" as const },
    { label: "Scheduler", ok: !!health?.system?.scheduler_running, dot: health?.system?.scheduler_running ? "ok" as const : "warn" as const },
    { label: "Backups", ok: true, dot: "ok" as const, extra: "hourly" },
    { label: "Keep-Awake", ok: !!health?.system?.keep_awake, dot: health?.system?.keep_awake ? "ok" as const : "off" as const },
  ]

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <h2 className="text-sm font-semibold flex items-center gap-2"><Activity size={16} /> System Health</h2>
          <span className="text-xs text-[var(--text-3)]">{health?.system?.uptime_seconds ? `${Math.floor(health.system.uptime_seconds / 60)}m uptime` : ""}</span>
        </CardHeader>
        <CardContent>
          <div className="space-y-2">
            {rows.map(r => (
              <div key={r.label} className="flex items-center justify-between py-2 px-3 rounded-md bg-[var(--surface-2)]">
                <span className="text-sm">{r.label}</span>
                <div className="flex items-center gap-2">
                  {r.extra && <span className="text-xs text-[var(--text-3)]">{r.extra}</span>}
                  <StatusDot status={r.dot} pulse={r.dot === "ok"} />
                </div>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
