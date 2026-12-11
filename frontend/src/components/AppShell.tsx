"use client"

import { useState, useEffect } from "react"
import { clsx } from "clsx"
import { usePortfolio } from "@/contexts/PortfolioContext"
import { StatusDot } from "@/components/ui/status-dot"
import { Button } from "@/components/ui/button"
import {
  LayoutDashboard, TrendingUp, Brain, Briefcase,
  FileText, BarChart3, ChartLine, Settings,
  Activity, Search, Sun, Moon, Play, Square, Menu,
  ChevronLeft, Terminal, Radio, Power
} from "lucide-react"
import { useTheme } from "next-themes"

type View = "mission" | "overview" | "markets" | "ai" | "positions" | "trades" | "strategies" | "backtesting" | "reports" | "health" | "monitoring" | "settings"

interface EngineState {
  nseAuto: boolean; nseRunning: boolean; nseScanCount: number; nseTradesPlaced: number
  cryptoAuto: boolean; cryptoRunning: boolean; cryptoScanCount: number; cryptoTradesPlaced: number
  cryptoWsMsgCount: number; cryptoSignalsCount: number
  dataMode: string; upstoxConnected: boolean; upstoxWs: boolean; upstoxStale: boolean
  upstoxAuth: boolean; cryptoWs: boolean; cryptoStale: boolean
  marketStatus: string; marketOpen: boolean; schedulerState: string
  keepAwake: boolean; lastCryptoScan: string | null
}

interface AppShellProps {
  eng: EngineState
  onToggleNse: () => void
  onToggleCrypto: () => void
  children: React.ReactNode
  activeView: View
  onNavigate: (v: View) => void
  market: 'nse' | 'crypto'
  onMarket: (market: 'nse' | 'crypto') => void
}

export default function AppShell({
  eng, onToggleNse, onToggleCrypto, children, activeView, onNavigate, market, onMarket
}: AppShellProps) {
  const { portfolio } = usePortfolio()
  const { theme, setTheme } = useTheme()
  const [navCollapsed, setNavCollapsed] = useState(true)
  const [mounted, setMounted] = useState(false)
  useEffect(() => { setMounted(true) }, [])

  const navItems: { id: View; label: string; icon: React.ElementType }[] = [
    { id: "mission", label: "Mission Control", icon: Radio },
    { id: "overview", label: "Overview", icon: LayoutDashboard },
    { id: "markets", label: "Markets", icon: TrendingUp },
    { id: "ai", label: "AI Intelligence", icon: Brain },
    { id: "positions", label: "Positions", icon: Briefcase },
    { id: "trades", label: "Orders & Trades", icon: FileText },
    { id: "strategies", label: "Strategies", icon: BarChart3 },
    { id: "backtesting", label: "Backtesting", icon: ChartLine },
    { id: "reports", label: "Reports", icon: FileText },
    { id: "health", label: "System Health", icon: Activity },
    { id: "monitoring", label: "Monitoring", icon: Terminal },
    { id: "settings", label: "Settings", icon: Settings },
  ]

  // Derive status strings
  const nseStatusLabel = !eng.nseAuto ? "DISABLED" : eng.nseRunning ? "SCANNING" : !eng.marketOpen ? "WAITING" : eng.schedulerState === "paused" ? "PAUSED" : "AWAITING"
  const nseStatusColor = eng.nseRunning ? "text-[var(--profit)]" : eng.nseAuto ? "text-[var(--warning)]" : "text-[var(--text-3)]"
  const cryptoStatusLabel = eng.cryptoRunning ? "SCANNING" : eng.cryptoAuto ? "IDLE" : "DISABLED"
  const cryptoStatusColor = eng.cryptoRunning ? "text-[var(--profit)]" : eng.cryptoAuto ? "text-[var(--warning)]" : "text-[var(--text-3)]"

  if (!mounted) return <div className="min-h-screen bg-[var(--bg)]" />

  return (
    <div className="flex h-screen overflow-hidden bg-[var(--bg)]">
      {/* Navigation Rail */}
      <nav aria-label="Main navigation" className={clsx(
        "flex flex-col bg-[var(--sidebar-bg)] border-r border-[var(--border-1)] transition-all duration-200 shrink-0",
        navCollapsed ? "w-14" : "w-52"
      )}>
        {/* Logo */}
        <div className="h-12 flex items-center px-3 border-b border-[var(--border-1)]">
          {!navCollapsed && (
            <span className="font-semibold text-sm text-[var(--text-1)] tracking-tight">
              Paper<span className="text-[var(--accent)]">Trade</span>
            </span>
          )}
          <button
            aria-label={navCollapsed ? 'Expand navigation' : 'Collapse navigation'}
            onClick={() => setNavCollapsed(!navCollapsed)}
            className="ml-auto p-1 rounded hover:bg-[var(--surface-3)] text-[var(--text-3)]"
          >
            {navCollapsed ? <Menu size={16} /> : <ChevronLeft size={16} />}
          </button>
        </div>

        {/* Nav Items */}
        <div className="flex-1 py-2 space-y-0.5 px-1.5 overflow-y-auto">
          {navItems.map(item => (
            <button
              key={item.id}
              aria-label={item.label}
              aria-current={activeView===item.id ? 'page' : undefined}
              onClick={() => onNavigate(item.id)}
              className={clsx(
                "w-full flex items-center gap-2.5 px-2.5 py-2 rounded-md text-sm transition-colors",
                activeView === item.id
                  ? "bg-[var(--accent)]/10 text-[var(--accent)] font-medium"
                  : "text-[var(--text-2)] hover:bg-[var(--surface-3)] hover:text-[var(--text-1)]"
              )}
              title={navCollapsed ? item.label : undefined}
            >
              <item.icon size={18} strokeWidth={1.8} />
              {!navCollapsed && <span className="truncate">{item.label}</span>}
              {/* Highlight Monitoring nav */}
              {item.id === "monitoring" && (
                <span className="ml-auto w-1.5 h-1.5 rounded-full bg-[var(--accent)]" />
              )}
            </button>
          ))}
        </div>

        {/* Bottom status */}
        <div className="p-2 border-t border-[var(--border-1)] space-y-1.5">
          {!navCollapsed && (
            <>
              <div className="flex items-center justify-between px-1 text-xs text-[var(--text-3)]">
                <span>NSE</span>
                <span className="tabular-nums font-medium text-[var(--text-1)]">
                  ₹{portfolio?.cash_balance?.toLocaleString("en-IN") ?? "—"}
                </span>
              </div>
              <div className="flex items-center justify-between px-1 text-xs text-[var(--text-3)]">
                <span>NSE P&L</span>
                <span className={clsx("tabular-nums font-medium", (portfolio?.realized_pnl || 0) >= 0 ? "text-[var(--profit)]" : "text-[var(--loss)]")}>
                  ₹{(portfolio?.realized_pnl || 0).toLocaleString("en-IN", { signDisplay: "exceptZero", minimumFractionDigits: 2 })}
                </span>
              </div>
            </>
          )}
          <div className="flex items-center justify-center gap-1.5">
            <StatusDot status={eng.upstoxAuth ? "ok" : "err"} pulse={eng.upstoxAuth} />
            {!navCollapsed && (
              <span className="text-xs text-[var(--text-3)]">{eng.upstoxAuth ? "Live" : "Offline"}</span>
            )}
          </div>
        </div>
      </nav>

      {/* Main Content */}
      <div className="flex-1 flex flex-col min-w-0 overflow-hidden">
        {/* Top Bar */}
        <header className="terminal-topbar border-b border-[var(--border-1)] bg-[var(--header-bg)] shrink-0">
          <select aria-label="Market workspace" className="input-field" value={market} onChange={e=>onMarket(e.target.value==='crypto'?'crypto':'nse')}><option value="nse">NSE · INR</option><option value="crypto">Crypto · USD</option></select>
          {/* Market Status */}
          <div className="flex items-center gap-1.5">
            <StatusDot
              status={eng.marketStatus === "open" ? "ok" : eng.marketStatus === "pre_open" ? "warn" : "off"}
              pulse={eng.marketStatus === "open"}
            />
            <span className="text-xs font-medium text-[var(--text-2)]">
              {eng.marketStatus === "open" ? "NSE Open" : eng.marketStatus === "pre_open" ? "Pre-Open" : "NSE Closed"}
            </span>
          </div>

          <span className="text-[var(--border-1)]">|</span>

          {/* NSE Engine status */}
          <div className="flex items-center gap-1.5">
            <StatusDot status={eng.nseRunning ? "ok" : eng.nseAuto ? "warn" : "off"} pulse={eng.nseRunning} />
            <span className={clsx("text-xs font-medium", nseStatusColor)}>
              NSE {nseStatusLabel}
            </span>
            <Button variant="ghost" size="sm" onClick={onToggleNse} title={eng.nseAuto ? "Stop NSE" : "Start NSE"}>
              {eng.nseAuto ? <Square size={12} /> : <Play size={12} />}
            </Button>
          </div>

          <span className="text-[var(--border-1)]">|</span>

          {/* Crypto Engine status */}
          <div className="flex items-center gap-1.5">
            <StatusDot status={eng.cryptoRunning ? "ok" : eng.cryptoAuto ? "warn" : "off"} pulse={eng.cryptoRunning} />
            <span className={clsx("text-xs font-medium", cryptoStatusColor)}>
              Crypto {cryptoStatusLabel}
            </span>
            <Button variant="ghost" size="sm" onClick={onToggleCrypto} title={eng.cryptoAuto ? "Stop Crypto" : "Start Crypto"}>
              {eng.cryptoAuto ? <Square size={12} /> : <Play size={12} />}
            </Button>
          </div>

          {/* WS msgs */}
          {eng.cryptoWsMsgCount > 0 && (
            <span className="text-xs text-[var(--text-3)] tabular-nums ml-1">
              {eng.cryptoWsMsgCount.toLocaleString()} WS
            </span>
          )}

          {/* Data source */}
          <div className="flex items-center gap-1.5 ml-2">
            <Radio size={12} className={clsx(
              eng.dataMode === "live" ? "text-[var(--profit)]" : "text-[var(--warning)]"
            )} />
            <span className="text-xs text-[var(--text-3)]">
              {market === 'crypto' ? 'Kraken' : eng.dataMode === 'live' ? 'Upstox' : eng.dataMode === 'historical' ? 'Historical' : 'Replay'}
            </span>
          </div>

          {/* WS indicator */}
          <div className="flex items-center gap-1">
            <span className="text-xs text-[var(--text-3)]">{market === 'crypto' ? eng.cryptoStale ? 'No fresh data' : eng.cryptoWs ? 'WS connected' : 'WS disconnected' : !eng.marketOpen ? 'NSE closed' : eng.upstoxStale ? 'No fresh data' : eng.upstoxWs ? 'WS connected' : 'WS disconnected'}</span>
          </div>

          {/* Spacer */}
          <div className="flex-1" />

          {/* Emergency kill switch */}
          <Button
            variant="danger"
            size="sm"
            onClick={async () => {
              if (eng.nseAuto) await fetch(`${process.env.NEXT_PUBLIC_API_URL || "/api"}/auto-trader/toggle`, { method: "POST" })
              if (eng.cryptoAuto) await fetch(`${process.env.NEXT_PUBLIC_API_URL || "/api"}/crypto/auto-trader/toggle`, { method: "POST" })
              setTimeout(() => window.location.reload(), 500)
            }}
            title="Emergency Stop — disable all autonomous trading"
          >
            <Power size={14} />
            <span className="hidden sm:inline ml-1">Kill</span>
          </Button>

          {/* Theme */}
          <button
            aria-label="Switch color theme"
            onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
            className="p-1.5 rounded-md hover:bg-[var(--surface-3)] text-[var(--text-3)]"
          >
            {theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}
          </button>
        </header>

        {/* Content area */}
        <main className="flex-1 overflow-auto">
          <div className="p-4 lg:p-6 animate-fade-in">
            {children}
          </div>
        </main>
      </div>
    </div>
  )
}
