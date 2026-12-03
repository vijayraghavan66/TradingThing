"use client"

import { useState, useEffect, useCallback } from "react"
import { Card, CardHeader, CardContent } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { FileText, Download } from "lucide-react"

export default function Reports() {
  const [report, setReport] = useState<any>(null)
  const [loading, setLoading] = useState(true)
  const apiUrl = "http://localhost:8001/api"

  const fetchLatest = useCallback(async () => {
    try {
      const res = await fetch(`${apiUrl}/analytics/daily-report`)
      const data = await res.json()
      setReport(data)
    } catch (_) {} finally { setLoading(false) }
  }, [])

  const generate = async () => {
    setLoading(true)
    try {
      const res = await fetch(`${apiUrl}/analytics/daily-report`, { method: "POST" })
      const data = await res.json()
      setReport(data)
    } catch (_) {} finally { setLoading(false) }
  }

  useEffect(() => { fetchLatest() }, [fetchLatest])

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <h2 className="text-sm font-semibold flex items-center gap-2"><FileText size={16} /> Daily Reports</h2>
          <Button variant="secondary" size="sm" onClick={generate} disabled={loading}>
            {loading ? "Generating..." : "Generate Now"}
          </Button>
        </CardHeader>
        <CardContent>
          {!report && !loading ? (
            <div className="text-center py-10 text-sm text-[var(--text-3)]">No reports yet</div>
          ) : report ? (
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <div>
                  <h3 className="font-medium">{report.date}</h3>
                  <p className="text-xs text-[var(--text-3)]">Generated {report.generated_at ? new Date(report.generated_at).toLocaleString("en-IN") : "—"}</p>
                </div>
                <Badge variant={report.market_status === "open" ? "profit" : "neutral"}>{report.market_status}</Badge>
              </div>

              <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
                <Stat label="Net P&L" value={`₹${(report.portfolio?.realized_pnl || 0).toFixed(2)}`} />
                <Stat label="Benchmark" value={`${(report.benchmark_return_pct || 0).toFixed(2)}%`} />
                <Stat label="Trades Today" value={report.trades_today?.length || 0} />
                <Stat label="Drawdown" value={`${(report.drawdown_pct || 0).toFixed(2)}%`} />
              </div>

              {report.symbol_returns && Object.keys(report.symbol_returns).length > 0 && (
                <div>
                  <h4 className="text-xs font-medium text-[var(--text-2)] mb-2">Symbol Returns</h4>
                  <div className="space-y-1">
                    {Object.entries(report.symbol_returns).map(([sym, ret]: any) => (
                      <div key={sym} className="flex justify-between text-xs">
                        <span>{sym.replace(".NS","")}</span>
                        <span className={ret >= 0 ? "text-[var(--profit)]" : "text-[var(--loss)]"}>{ret.toFixed(2)}%</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          ) : null}
        </CardContent>
      </Card>
    </div>
  )
}

function Stat({ label, value }: { label: string; value: any }) {
  return (
    <div className="p-3 rounded-lg bg-[var(--surface-2)] border border-[var(--border-1)]">
      <div className="text-xs text-[var(--text-3)]">{label}</div>
      <div className="text-lg font-semibold tabular-nums">{value}</div>
    </div>
  )
}
