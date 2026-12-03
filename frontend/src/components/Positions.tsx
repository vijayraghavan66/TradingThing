"use client"

import { usePortfolio } from "@/contexts/PortfolioContext"
import { Card, CardHeader, CardContent } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { clsx } from "clsx"

export default function Positions() {
  const { positions, isLoading } = usePortfolio()

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <h2 className="text-sm font-semibold">Open Positions</h2>
          <span className="text-xs text-[var(--text-3)]">{positions?.length || 0} active</span>
        </CardHeader>
        <CardContent>
          {!positions || positions.length === 0 ? (
            <div className="text-center py-10">
              <p className="text-sm text-[var(--text-3)]">No open positions</p>
              <p className="text-xs text-[var(--text-3)] mt-1">Positions created by paper trades will appear here</p>
            </div>
          ) : (
            <div className="overflow-auto">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Symbol</th>
                    <th>Side</th>
                    <th className="text-right">Qty</th>
                    <th className="text-right">Avg Price</th>
                    <th className="text-right">Current</th>
                    <th className="text-right">Market Value</th>
                    <th className="text-right">Unrealized P&L</th>
                    <th className="text-right">P&L %</th>
                  </tr>
                </thead>
                <tbody>
                  {positions.map((pos: any) => (
                    <tr key={pos.id}>
                      <td className="font-medium">{pos.symbol?.replace(".NS","")}</td>
                      <td><Badge variant={pos.side === "long" ? "profit" : "loss"}>{pos.side?.toUpperCase()}</Badge></td>
                      <td className="text-right tabular-nums">{pos.quantity}</td>
                      <td className="text-right tabular-nums">₹{pos.average_price?.toFixed(2)}</td>
                      <td className="text-right tabular-nums">₹{pos.current_price?.toFixed(2)}</td>
                      <td className="text-right tabular-nums">₹{pos.market_value?.toFixed(2)}</td>
                      <td className={clsx("text-right tabular-nums font-medium", pos.unrealized_pnl >= 0 ? "text-[var(--profit)]" : "text-[var(--loss)]")}>
                        ₹{pos.unrealized_pnl?.toFixed(2)}
                      </td>
                      <td className={clsx("text-right tabular-nums", pos.unrealized_pnl_percent >= 0 ? "text-[var(--profit)]" : "text-[var(--loss)]")}>
                        {pos.unrealized_pnl_percent?.toFixed(2)}%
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
