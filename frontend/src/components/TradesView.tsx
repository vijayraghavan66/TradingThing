"use client"

import { useState, useEffect, useCallback } from "react"
import { Card, CardHeader, CardContent } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { clsx } from "clsx"

interface Trade {
  id: number; symbol: string; side: string; quantity: number
  fill_price: number; fill_value: number; transaction_cost: number
  pnl: number | null; trade_type: string; strategy_name: string; filled_at: string
}

export default function TradesView() {
  const [trades, setTrades] = useState<Trade[]>([])
  const [loading, setLoading] = useState(true)
  const apiUrl = "http://localhost:8001/api"

  const fetchTrades = useCallback(async () => {
    try {
      const res = await fetch(`${apiUrl}/analytics/trades`); const data = await res.json()
      setTrades(data.trades || [])
    } catch (_) {} finally { setLoading(false) }
  }, [])

  useEffect(() => { fetchTrades(); const i = setInterval(fetchTrades, 30000); return () => clearInterval(i) }, [fetchTrades])

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <h2 className="text-sm font-semibold">Order & Trade History</h2>
          <span className="text-xs text-[var(--text-3)]">{trades.length} entries</span>
        </CardHeader>
        <CardContent>
          {trades.length === 0 ? (
            <div className="text-center py-10 text-sm text-[var(--text-3)]">No trades recorded yet</div>
          ) : (
            <div className="overflow-auto max-h-[600px]">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Symbol</th><th>Side</th><th className="text-right">Qty</th>
                    <th className="text-right">Price</th><th className="text-right">Value</th>
                    <th className="text-right">Cost</th><th className="text-right">P&L</th>
                    <th>Strategy</th><th className="text-right">Time</th>
                  </tr>
                </thead>
                <tbody>
                  {trades.map(t => (
                    <tr key={t.id}>
                      <td className="font-medium">{t.symbol?.replace(".NS","")}</td>
                      <td><Badge variant={t.side === "buy" ? "profit" : "loss"}>{t.side?.toUpperCase()}</Badge></td>
                      <td className="text-right tabular-nums">{t.quantity}</td>
                      <td className="text-right tabular-nums">₹{t.fill_price?.toFixed(2)}</td>
                      <td className="text-right tabular-nums">₹{t.fill_value?.toFixed(2)}</td>
                      <td className="text-right tabular-nums text-[var(--text-3)]">₹{t.transaction_cost?.toFixed(2)}</td>
                      <td className={clsx("text-right tabular-nums font-medium", (t.pnl || 0) >= 0 ? "text-[var(--profit)]" : "text-[var(--loss)]")}>
                        {t.pnl != null ? `₹${t.pnl.toFixed(2)}` : "—"}
                      </td>
                      <td className="text-xs text-[var(--text-3)]">{t.strategy_name || "manual"}</td>
                      <td className="text-right text-xs text-[var(--text-3)]">
                        {t.filled_at ? new Date(t.filled_at).toLocaleString("en-IN", { hour:"2-digit",minute:"2-digit",second:"2-digit" }) : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
