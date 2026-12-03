"use client"

import { useState, useEffect, useCallback } from "react"
import { Card, CardHeader, CardContent } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Banknote, Shield, Eye, EyeOff, ToggleLeft } from "lucide-react"
import { getUpstoxStatus, setAnalyticsToken, verifyUpstoxAuth, getDataMode, setDataMode } from "@/lib/api"
import { clsx } from "clsx"

export default function SettingsView({ onUpdated }: { onUpdated?: () => void }) {
  const [token, setToken] = useState("")
  const [upstox, setUpstox] = useState<any>({})
  const [mode, setMode] = useState("live")
  const [showToken, setShowToken] = useState(false)
  const [msg, setMsg] = useState("")
  const [saving, setSaving] = useState(false)

  const fetchState = useCallback(async () => {
    try {
      const [u, m] = await Promise.all([getUpstoxStatus(), getDataMode()])
      setUpstox(u); setMode(m.mode || "live")
    } catch (_) {}
  }, [])

  useEffect(() => { fetchState() }, [fetchState])

  const handleSave = async () => {
    if (!token) { setMsg("Token required"); return }
    setSaving(true); setMsg("")
    try {
      const res = await setAnalyticsToken(token)
      setMsg(res.success ? "Saved to Keychain" : `Failed: ${res.message || res.detail}`)
      if (res.success) { setToken(""); await fetchState(); onUpdated?.() }
    } catch (e: any) { setMsg(e.message) }
    finally { setSaving(false) }
  }

  const handleVerify = async () => {
    setMsg("Verifying...")
    try {
      const res = await verifyUpstoxAuth()
      setMsg(res.success ? "Auth verified" : `Failed: ${res.message}`)
      fetchState(); onUpdated?.()
    } catch (e: any) { setMsg(e.message) }
  }

  const changeMode = async (m: string) => {
    try {
      const res = await setDataMode(m); setMode(res.mode || m)
      onUpdated?.()
    } catch (e: any) { setMsg(e.message) }
  }

  return (
    <div className="space-y-4 max-w-2xl">
      <Card>
        <CardHeader>
          <h2 className="text-sm font-semibold"><Shield size={16} className="inline mr-1" />Upstox Connection</h2>
          <span className="text-xs text-[var(--text-3)]">macOS Keychain</span>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-2 gap-3 mb-4">
            <StatusRow label="Token" ok={upstox?.token_configured} />
            <StatusRow label="API" ok={upstox?.api_connected} />
            <StatusRow label="Auth Verified" ok={upstox?.auth_verified} />
            <StatusRow label="WS Connected" ok={upstox?.websocket_connected} />
          </div>

          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-[var(--text-2)]">Analytics Token</span>
              <button onClick={() => setShowToken(!showToken)} className="text-xs text-[var(--accent)]">
                {showToken ? "Hide" : "Enter Token"}
              </button>
            </div>
            {showToken && (
              <>
                <div className="flex gap-2">
                  <input
                    type="password" value={token}
                    onChange={e => setToken(e.target.value)}
                    placeholder="Paste your Upstox Analytics Token"
                    className="input flex-1"
                  />
                  <Button variant="primary" onClick={handleSave} disabled={saving}>{saving ? "..." : "Save"}</Button>
                  <Button variant="secondary" onClick={handleVerify}>Verify</Button>
                </div>
              </>
            )}
          </div>
          {msg && (
            <p className={clsx("text-xs mt-2", msg.startsWith("Auth") || msg.startsWith("Saved") ? "text-[var(--profit)]" : "text-[var(--loss)]")}>
              {msg}
            </p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <h2 className="text-sm font-semibold"><ToggleLeft size={16} className="inline mr-1" />Data Mode</h2>
        </CardHeader>
        <CardContent>
          <div className="flex gap-2">
            {["live","historical","replay"].map(m => (
              <button
                key={m}
                onClick={() => changeMode(m)}
                className={clsx("px-3 py-1.5 rounded-md text-xs font-medium transition-colors", mode === m ? "bg-[var(--accent)] text-white" : "bg-[var(--surface-2)] text-[var(--text-2)] hover:bg-[var(--surface-3)]")}
              >
                {m}
              </button>
            ))}
          </div>
          <p className="text-xs text-[var(--text-3)] mt-2">
            {mode === "live" && "Upstox V3 only — pauses on stale data"}
            {mode === "historical" && "Upstox candles + yfinance fallback"}
            {mode === "replay" && "yfinance only — no auto-trading"}
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <h2 className="text-sm font-semibold"><Banknote size={16} className="inline mr-1" />Safety</h2>
        </CardHeader>
        <CardContent className="text-xs text-[var(--text-3)] space-y-1">
          <p>🔒 Token stored in macOS Keychain — never logged</p>
          <p>⛔ No real broker orders — paper trading only</p>
          <p>⚠️ Live mode pauses on stale/disconnected data</p>
          <p>✅ All execution passes through transactional pipeline</p>
        </CardContent>
      </Card>
    </div>
  )
}

function StatusRow({ label, ok }: { label: string; ok?: boolean }) {
  return (
    <div className="flex items-center justify-between py-1 px-2 rounded bg-[var(--surface-2)] text-xs">
      <span className="text-[var(--text-3)]">{label}</span>
      <span className={clsx("font-mono font-medium", ok ? "text-[var(--profit)]" : "text-[var(--text-2)]")}>
        {ok ? "OK" : "—"}
      </span>
    </div>
  )
}
