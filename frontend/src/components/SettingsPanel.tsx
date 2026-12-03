"use client"

import { useState, useEffect } from 'react'

interface UpstoxStatus {
  token_configured: boolean
  api_connected: boolean
  auth_verified: boolean
  websocket_connected: boolean
  subscribed_instruments: number
  data_mode: string
  stale: boolean
  last_update: string | null
}

export default function SettingsPanel() {
  const [token, setToken] = useState('')
  const [status, setStatus] = useState<UpstoxStatus | null>(null)
  const [isSaving, setIsSaving] = useState(false)
  const [message, setMessage] = useState('')
  const [showToken, setShowToken] = useState(false)
  const [mode, setMode] = useState('live')

  const apiUrl = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8001/api'

  const fetchStatus = async () => {
    try {
      const res = await fetch(`${apiUrl}/market/upstox/status`)
      const data = await res.json()
      setStatus(data)
    } catch (_) {}
  }

  const fetchMode = async () => {
    try {
      const res = await fetch(`${apiUrl}/market/mode`)
      const data = await res.json()
      setMode(data.mode)
    } catch (_) {}
  }

  useEffect(() => {
    fetchStatus()
    fetchMode()
    const interval = setInterval(() => { fetchStatus(); fetchMode() }, 15000)
    return () => clearInterval(interval)
  }, [])

  const handleSave = async () => {
    if (!token) { setMessage('Analytics Token is required'); return }
    setIsSaving(true)
    setMessage('')

    try {
      const res = await fetch(`${apiUrl}/market/upstox/set-token`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token_value: token }),
      })
      const data = await res.json()

      if (data.success) {
        setMessage('✅ ' + data.message)
        setToken('')
        await fetchStatus()

        if (data.verification?.success) {
          setMessage('✅ Token verified with Upstox V3!')
        } else {
          setMessage('⚠️ Saved, but verification failed: ' + (data.verification?.message || 'check token'))
        }
      } else {
        setMessage('❌ ' + (data.detail || data.message || 'Failed'))
      }
    } catch (error: any) {
      setMessage('❌ Error: ' + error.message)
    } finally {
      setIsSaving(false)
    }
  }

  const handleVerify = async () => {
    setMessage('Verifying...')
    try {
      const res = await fetch(`${apiUrl}/market/upstox/verify`, { method: 'POST' })
      const data = await res.json()
      if (data.success) {
        setMessage('✅ Authentication verified with Upstox V3!')
        fetchStatus()
      } else {
        setMessage('❌ ' + (data.message || 'Verification failed'))
      }
    } catch (error: any) {
      setMessage('❌ ' + error.message)
    }
  }

  const handleSetMode = async (newMode: string) => {
    try {
      const res = await fetch(`${apiUrl}/market/mode?mode=${newMode}`, { method: 'POST' })
      const data = await res.json()
      setMode(data.mode)
      setMessage(`Mode: ${data.mode}`)
      fetchStatus()
    } catch (error: any) {
      setMessage('❌ ' + error.message)
    }
  }

  const handleToggleAutoTrader = async () => {
    try {
      const res = await fetch(`${apiUrl}/auto-trader/toggle`, { method: 'POST' })
      const data = await res.json()
      setMessage(data.running ? '▶️ Auto-trader started' : '⏹️ Auto-trader stopped')
    } catch (error: any) {
      setMessage('❌ ' + error.message)
    }
  }

  return (
    <div className="bg-dark-900 rounded-lg border border-dark-800 p-4 space-y-6">
      <div className="flex items-center justify-between">
        <h3 className="text-lg font-semibold text-white">Settings &amp; Connection</h3>
        <span className="text-xs text-dark-400">macOS Keychain</span>
      </div>

      {/* Status */}
      <div className="grid grid-cols-2 gap-3">
        <StatusBadge label="Token" ok={status?.token_configured} />
        <StatusBadge label="API" ok={status?.api_connected} />
        <StatusBadge label="Auth" ok={status?.auth_verified} />
        <StatusBadge label="WS" ok={status?.websocket_connected} />
        <StatusBadge label="Data Fresh" ok={!status?.stale && status?.last_update != null} />
        <StatusBadge label="Mode" text={mode} />
      </div>

      {/* Mode selection */}
      <div>
        <label className="block text-xs text-dark-400 mb-2">Data Mode</label>
        <div className="flex space-x-2">
          {['live', 'historical', 'replay'].map(m => (
            <button
              key={m}
              onClick={() => handleSetMode(m)}
              className={`px-3 py-1.5 rounded text-xs font-medium transition-colors ${
                mode === m
                  ? 'bg-primary-600 text-white'
                  : 'bg-dark-800 text-dark-300 hover:bg-dark-700'
              }`}
            >
              {m}
            </button>
          ))}
        </div>
        <p className="text-xs text-dark-500 mt-1">
          {mode === 'live' && '🔴 Live — Upstox V3 only; pauses on stale data'}
          {mode === 'historical' && '🟡 Historical — Upstox candles + yfinance fallback'}
          {mode === 'replay' && '🟢 Replay — yfinance only; no auto-trading'}
        </p>
      </div>

      {/* Analytics Token Entry */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <h4 className="text-sm font-medium text-dark-300">Upstox Analytics Token</h4>
          <button
            onClick={() => setShowToken(!showToken)}
            className="text-xs text-primary-400 hover:text-primary-300"
          >
            {showToken ? 'Hide' : 'Enter Token'}
          </button>
        </div>

        {showToken && (
          <>
            <div>
              <label className="block text-xs text-dark-400 mb-1">
                Analytics Token (read-only)
              </label>
              <input
                type="password"
                value={token}
                onChange={e => setToken(e.target.value)}
                placeholder="Paste your Analytics Token from Upstox Console"
                className="w-full px-3 py-2 bg-dark-950 border border-dark-800 rounded-lg text-white text-sm
                           focus:outline-none focus:border-primary-500 placeholder:text-dark-600"
              />
              <p className="text-xs text-dark-500 mt-1">
                From <a href="https://console.upstox.com/" className="text-primary-400" target="_blank" rel="noreferrer">Upstox Console</a> → My Apps → Analytics Token
              </p>
            </div>
            <div className="flex space-x-3">
              <button
                onClick={handleSave}
                disabled={isSaving}
                className="flex-1 px-4 py-2 bg-primary-600 hover:bg-primary-700 text-white rounded-lg
                           font-medium transition-colors disabled:opacity-50"
              >
                {isSaving ? 'Saving...' : 'Save to Keychain'}
              </button>
              <button
                onClick={handleVerify}
                className="px-4 py-2 bg-dark-800 hover:bg-dark-700 text-white rounded-lg font-medium transition-colors"
              >
                Verify
              </button>
            </div>
          </>
        )}
      </div>

      {/* Auto-trader controls */}
      <div>
        <button
          onClick={handleToggleAutoTrader}
          className="w-full px-4 py-2 bg-dark-800 hover:bg-dark-700 text-white rounded-lg font-medium transition-colors"
        >
          Toggle Auto-Trader
        </button>
      </div>

      {message && (
        <div className={`text-sm p-3 rounded ${
          message.startsWith('✅')
            ? 'bg-green-500/10 text-green-400 border border-green-500/20'
            : message.startsWith('⚠️')
            ? 'bg-yellow-500/10 text-yellow-400 border border-yellow-500/20'
            : 'bg-red-500/10 text-red-400 border border-red-500/20'
        }`}>
          {message}
        </div>
      )}

      <div className="text-xs text-dark-500 space-y-1">
        <p>🔒 Token stored in macOS Keychain — never logged or exposed</p>
        <p>📡 V3 read-only market data — no trading permissions</p>
        <p>⛔ Real broker orders are never submitted</p>
        <p>⚠️ Live mode: trading pauses when data is stale</p>
      </div>
    </div>
  )
}

function StatusBadge({ label, ok, text }: { label: string; ok?: boolean; text?: string }) {
  return (
    <div className="flex items-center justify-between p-2 bg-dark-950 rounded">
      <span className="text-xs text-dark-400">{label}</span>
      {text ? (
        <span className="text-xs font-mono text-primary-400">{text}</span>
      ) : (
        <span className={`w-2 h-2 rounded-full ${
          ok ? 'bg-green-400 shadow-[0_0_6px_rgba(74,222,128,0.5)]' : 'bg-dark-700'
        }`} />
      )}
    </div>
  )
}
