"use client"

import { usePortfolio } from "@/contexts/PortfolioContext"
import { Card, CardHeader, CardContent } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { StatusDot } from "@/components/ui/status-dot"
import CandlestickChart from "@/components/CandlestickChart"
import MarketScanner from "@/components/MarketScanner"
import { ArrowUpRight, ArrowDownRight, Wallet, TrendingUp, DollarSign, BarChart3 } from "lucide-react"
import { clsx } from "clsx"
import { useEffect, useState } from "react"

function StatCard({ label, value, sub, icon: Icon, trend }: {
  label: string; value: string; sub?: string; icon: React.ElementType; trend?: "up" | "down" | "flat"
}) {
  return (
    <Card className="p-4">
      <div className="flex items-start justify-between">
        <div className="space-y-1">
          <span className="text-xs text-[var(--text-3)] uppercase tracking-wide">{label}</span>
          <div className="text-xl font-semibold tabular-nums text-[var(--text-1)]">{value}</div>
          {sub && (
            <span className={clsx("text-xs font-medium tabular-nums", trend === "up" ? "text-[var(--profit)]" : trend === "down" ? "text-[var(--loss)]" : "text-[var(--text-3)]")}>
              {sub}
            </span>
          )}
        </div>
        <div className="p-2 rounded-lg bg-[var(--surface-2)]">
          <Icon size={18} className="text-[var(--text-3)]" />
        </div>
      </div>
    </Card>
  )
}

export default function Overview({ eng }: { eng?: any }) {
  const { portfolio, positions, totalEquity } = usePortfolio()
  const p = portfolio
  const unrealizedPnl = p?.unrealized_pnl ?? 0

  return (
    <div className="space-y-6">
      {/* Stats Grid */}
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
        <StatCard
          label="Total Equity"
          value={`₹${totalEquity.toLocaleString("en-IN", { minimumFractionDigits: 2 })}`}
          sub={p ? `${p.return_percent >= 0 ? "+" : ""}${p.return_percent.toFixed(2)}%` : "0.00%"}
          icon={Wallet}
          trend={p && p.return_percent > 0 ? "up" : p && p.return_percent < 0 ? "down" : "flat"}
        />
        <StatCard label="Available Cash" value={`₹${p?.cash_balance?.toLocaleString("en-IN") ?? "0"}`} icon={DollarSign} />
        <StatCard
          label="Unrealized P&L"
          value={`₹${unrealizedPnl.toLocaleString("en-IN", { minimumFractionDigits: 2 })}`}
          sub={p ? `${totalEquity > 0 ? ((unrealizedPnl / totalEquity) * 100).toFixed(2) : "0.00"}%` : undefined}
          icon={TrendingUp}
          trend={unrealizedPnl > 0 ? "up" : unrealizedPnl < 0 ? "down" : "flat"}
        />
        <StatCard
          label="Realized P&L"
          value={`₹${(p?.realized_pnl || 0).toLocaleString("en-IN", { minimumFractionDigits: 2 })}`}
          icon={BarChart3}
          trend={(p?.realized_pnl || 0) > 0 ? "up" : (p?.realized_pnl || 0) < 0 ? "down" : "flat"}
        />
        <StatCard label="Open Positions" value={`${positions?.length || 0}`} icon={Briefcase} />
      </div>

      {/* Chart + Scanner */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div className="lg:col-span-2">
          <CandlestickChart symbol="RELIANCE.NS" period="1mo" interval="1d" />
        </div>
        <div>
          <MarketScanner />
        </div>
      </div>

      {/* Positions + AI summary */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Card>
          <CardHeader>
            <h3 className="text-sm font-semibold">Active Positions</h3>
          </CardHeader>
          <CardContent>
            {!positions || positions.length === 0 ? (
              <p className="text-sm text-[var(--text-3)] py-4 text-center">No active positions</p>
            ) : (
              <div className="space-y-3">
                {positions.slice(0, 5).map((pos: any) => (
                  <div key={pos.id} className="flex items-center justify-between text-sm">
                    <span className="font-medium">{pos.symbol?.replace(".NS", "")}</span>
                    <span className="tabular-nums text-[var(--text-2)]">{pos.quantity} @ ₹{pos.average_price?.toFixed(2)}</span>
                    <span className={clsx("tabular-nums font-medium", pos.unrealized_pnl >= 0 ? "text-[var(--profit)]" : "text-[var(--loss)]")}>
                      ₹{pos.unrealized_pnl?.toFixed(2)}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <h3 className="text-sm font-semibold">Latest AI Decisions</h3>
            {eng?.cryptoAiDecisions?.length > 0 && (
              <span className="text-xs text-[var(--accent)]">{eng.cryptoAiDecisions.length} decisions</span>
            )}
          </CardHeader>
          <CardContent>
            {(!eng?.cryptoAiDecisions || eng.cryptoAiDecisions.length === 0) ? (
              <div className="space-y-3 text-sm text-[var(--text-3)]">
                <div className="flex items-center gap-2">
                  <StatusDot status="off" />
                  <span>AI decisions appear here when the engine detects opportunities</span>
                </div>
                <p className="text-xs">llama3.2:3b — active</p>
              </div>
            ) : (
              <div className="space-y-2 max-h-[280px] overflow-auto">
                {eng.cryptoAiDecisions.slice(0, 5).map((d: any, i: number) => (
                  <div key={i} className={clsx(
                    "p-2.5 rounded text-xs border",
                    d.signal === "buy" ? "border-[var(--profit)]/20 bg-[var(--profit)]/5" :
                    d.signal === "sell" ? "border-[var(--loss)]/20 bg-[var(--loss)]/5" :
                    "border-[var(--border-1)] bg-[var(--surface-2)]"
                  )}>
                    <div className="flex items-center justify-between mb-1">
                      <div className="flex items-center gap-1.5">
                        <span className="font-medium">{d.symbol}</span>
                        <Badge variant={d.signal === "buy" ? "profit" : d.signal === "sell" ? "loss" : "neutral"} dot>
                          {d.signal?.toUpperCase()}
                        </Badge>
                      </div>
                      <div className="flex items-center gap-2 text-[var(--text-3)]">
                        <span className="tabular-nums">{d.confidence?.toFixed(0)}%</span>
                        <Badge variant="accent">{d.ai_generated ? d.model || "AI" : "SMA-20"}</Badge>
                      </div>
                    </div>
                    {d.reasoning && (
                      <p className="text-[var(--text-2)] mt-0.5 line-clamp-2 leading-relaxed">{d.reasoning}</p>
                    )}
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  )
}

function BriefcaseIcon(props: any) { return <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" {...props}><rect x="2" y="7" width="20" height="14" rx="2" ry="2"/><path d="M16 7V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v2"/></svg> }
const Briefcase = BriefcaseIcon
