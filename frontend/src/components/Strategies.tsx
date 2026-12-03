"use client"

import { useState, useEffect, useCallback } from "react"
import { Card, CardHeader, CardContent } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { getStrategyLeaderboard, analyzeStrategy } from "@/lib/api"
import { clsx } from "clsx"

export default function Strategies() {
  const [strategies, setStrategies] = useState<any[]>([])
  const [loading, setLoading] = useState(true)

  const fetchData = useCallback(async () => {
    try { const data = await getStrategyLeaderboard(); setStrategies(data.leaderboard || []) }
    catch (_) {} finally { setLoading(false) }
  }, [])

  useEffect(() => { fetchData() }, [fetchData])

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <h2 className="text-sm font-semibold">Strategy Leaderboard</h2>
          <span className="text-xs text-[var(--text-3)]">4 active strategies</span>
        </CardHeader>
        <CardContent>
          {strategies.length === 0 ? (
            <div className="text-center py-10 text-sm text-[var(--text-3)]">
              No strategy data yet. Performance appears as strategies execute trades.
            </div>
          ) : (
            <div className="space-y-2">
              {strategies.map((s: any, i: number) => (
                <div key={s.name || i} className="p-3 rounded-lg border border-[var(--border-1)] bg-[var(--surface-2)]">
                  <div className="flex items-center justify-between mb-1.5">
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-medium text-[var(--text-3)]">#{s.rank}</span>
                      <span className="font-medium text-sm">{s.name}</span>
                      <Badge variant="neutral">{s.strategy_type}</Badge>
                    </div>
                  </div>
                  <div className="grid grid-cols-4 gap-2 text-xs">
                    <div><span className="text-[var(--text-3)]">Trades:</span> {s.total_trades}</div>
                    <div className={clsx(s.win_rate >= 50 ? "text-[var(--profit)]" : "text-[var(--text-2)]")}>
                      Win: {s.win_rate?.toFixed(1)}%
                    </div>
                    <div className={clsx(s.total_pnl >= 0 ? "text-[var(--profit)]" : "text-[var(--loss)]")}>
                      P&L: ₹{s.total_pnl?.toFixed(2)}
                    </div>
                    <div className="text-[var(--text-2)]">PF: {s.profit_factor?.toFixed(2)}</div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
