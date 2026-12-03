"use client"

import { useEffect, useState, useCallback } from "react"
import { usePortfolio } from "@/contexts/PortfolioContext"
import AppShell from "@/components/AppShell"
import CryptoOverview from "@/components/CryptoOverview"
import Overview from "@/components/Overview"
import Markets from "@/components/Markets"
import AIIntelligence from "@/components/AIIntelligence"
import Positions from "@/components/Positions"
import TradesView from "@/components/TradesView"
import ExperimentalPortfolios from "@/components/ExperimentalPortfolios"
import Strategies from "@/components/Strategies"
import Backtesting from "@/components/Backtesting"
import Reports from "@/components/Reports"
import SystemHealth from "@/components/SystemHealth"
import SettingsView from "@/components/SettingsView"
import Monitoring from "@/components/Monitoring"

type View = "overview" | "markets" | "ai" | "positions" | "trades" | "strategies" | "backtesting" | "reports" | "health" | "monitoring" | "settings"

interface EngineState {
  nseAuto: boolean; nseRunning: boolean; nseScanCount: number; nseTradesPlaced: number
  cryptoAuto: boolean; cryptoRunning: boolean; cryptoScanCount: number; cryptoTradesPlaced: number
  cryptoWsMsgCount: number; cryptoAiDecisions: any[]; cryptoSignalsCount: number
  dataMode: string; upstoxConnected: boolean; upstoxWs: boolean; upstoxStale: boolean
  upstoxAuth: boolean; cryptoWs: boolean; cryptoStale: boolean
  marketStatus: string; marketOpen: boolean; schedulerState: string
  keepAwake: boolean
  lastCryptoScan: string | null
}

export default function Dashboard() {
  const [eng, setEng] = useState<EngineState>({
    nseAuto: false, nseRunning: false, nseScanCount: 0, nseTradesPlaced: 0,
    cryptoAuto: false, cryptoRunning: false, cryptoScanCount: 0, cryptoTradesPlaced: 0,
    cryptoWsMsgCount: 0, cryptoAiDecisions: [], cryptoSignalsCount: 0,
    dataMode: "live", upstoxConnected: false, upstoxWs: false, upstoxStale: true,
    upstoxAuth: false, cryptoWs: false, cryptoStale: true,
    marketStatus: "closed", marketOpen: false, schedulerState: "idle",
    keepAwake: false,
    lastCryptoScan: null,
  })
  const [market, setMarket] = useState<"nse" | "crypto">("nse")
  const [activeView, setActiveView] = useState<View>("overview")

  const apiUrl = process.env.NEXT_PUBLIC_API_URL || "/api"

  const fetchStatus = useCallback(async () => {
    try {
      const sysRes = await fetch(`${apiUrl}/system/status`).then(r => r.json()).catch(() => ({}))
      const marketRes = await fetch(`${apiUrl}/market/status`).then(r => r.json()).catch(() => ({}))
      const s = sysRes?.scheduler || {}
      const c = s?.crypto_trader || {}
      setEng({
        nseAuto: s?.autonomous_enabled || false,
        nseRunning: s?.trader_running || false,
        nseScanCount: s?.trader_scan_count || 0,
        nseTradesPlaced: s?.trader_trades_placed || 0,
        cryptoAuto: s?.crypto_autonomous_enabled || false,
        cryptoRunning: c?.running || false,
        cryptoScanCount: c?.scan_count || 0,
        cryptoTradesPlaced: c?.trades_placed || 0,
        cryptoWsMsgCount: c?.ws_message_count || 0,
        dataMode: s?.data_mode || "live",
        upstoxConnected: sysRes?.upstox?.auth_valid || false,
        upstoxWs: sysRes?.upstox?.ws_connected || false,
        upstoxStale: sysRes?.upstox?.stale !== false,
        upstoxAuth: sysRes?.upstox?.auth_valid || false,
        cryptoWs: c?.ws_connected || false,
        cryptoStale: c?.stale !== false,
        cryptoAiDecisions: c?.ai_decisions || [],
        cryptoSignalsCount: c?.current_signals_count || 0,
        marketStatus: marketRes?.status || (marketRes?.is_open ? "open" : "closed"),
        marketOpen: marketRes?.is_open || false,
        schedulerState: s?.scheduler_state || "idle",
        keepAwake: s?.keep_awake || false,
        lastCryptoScan: c?.last_scan || null,
      })
    } catch (_) {}
  }, [apiUrl])

  useEffect(() => {
    fetchStatus()
    const interval = setInterval(fetchStatus, 10000)
    return () => clearInterval(interval)
  }, [fetchStatus])

  const toggleNse = async () => {
    try {
      const res = await fetch(`${apiUrl}/auto-trader/toggle`, { method: "POST" })
      if (res.ok) await fetchStatus()
    } catch (_) {}
  }

  const toggleCrypto = async () => {
    try {
      const res = await fetch(`${apiUrl}/crypto/auto-trader/toggle`, { method: "POST" })
      if (res.ok) await fetchStatus()
    } catch (_) {}
  }

  return (
    <AppShell
      eng={eng}
      onToggleNse={toggleNse}
      onToggleCrypto={toggleCrypto}
      activeView={activeView}
      onNavigate={setActiveView}
    >
      {activeView === "overview" && <>
        <label className="flex items-center gap-3 mb-3">Overview market
          <select className="input-field" value={market} onChange={e => setMarket(e.target.value === "crypto" ? "crypto" : "nse")}>
            <option value="nse">NSE · INR</option><option value="crypto">Kraken spot · USD</option>
          </select>
        </label>
        {market === "nse" ? <Overview eng={eng} /> : <CryptoOverview running={eng.cryptoRunning} enabled={eng.cryptoAuto} />}
      </>}
      {activeView === "markets" && <Markets />}
      {activeView === "ai" && <AIIntelligence />}
      {activeView === "positions" && <Positions />}
      {activeView === "trades" && <TradesView />}
      {activeView === "strategies" && <><Strategies /><ExperimentalPortfolios /></>}
      {activeView === "backtesting" && <Backtesting />}
      {activeView === "reports" && <Reports />}
      {activeView === "health" && <SystemHealth />}
      {activeView === "monitoring" && <Monitoring />}
      {activeView === "settings" && <SettingsView onUpdated={fetchStatus} />}
    </AppShell>
  )
}
