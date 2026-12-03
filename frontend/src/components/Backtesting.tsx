"use client"

import { useState } from "react"
import { Card, CardHeader, CardContent } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { clsx } from "clsx"

export default function Backtesting() {
  const [symbol, setSymbol] = useState("RELIANCE.NS")
  const [strategy, setStrategy] = useState("ema_cross")
  const [period, setPeriod] = useState("1mo")
  const [result, setResult] = useState<any>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState("")
  const apiUrl = "http://localhost:8001/api"

  const runBacktest = async () => {
    setLoading(true); setError(""); setResult(null)
    try {
      const res = await fetch(`${apiUrl}/analytics/backtest`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ symbol, strategy_type: strategy, period, capital: 100000 }),
      })
      const data = await res.json()
      if (data.error) setError(data.error)
      else setResult(data)
    } catch (e: any) { setError(e.message) }
    finally { setLoading(false) }
  }

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <h2 className="text-sm font-semibold">Backtesting Laboratory</h2>
          <span className="text-xs text-[var(--text-3)]">Isolated virtual portfolios</span>
        </CardHeader>
        <CardContent>
          <div className="flex flex-wrap gap-3 mb-4">
            <select value={symbol} onChange={e => setSymbol(e.target.value)} className="input w-auto">
              {["RELIANCE.NS","TATASTEEL.NS","INFY.NS","HDFCBANK.NS"].map(s => <option key={s} value={s}>{s.replace(".NS","")}</option>)}
            </select>
            <select value={strategy} onChange={e => setStrategy(e.target.value)} className="input w-auto">
              <option value="ema_cross">EMA Crossover</option>
              <option value="rsi">RSI</option>
              <option value="macd">MACD</option>
              <option value="ai">AI (llama3.2:3b)</option>
            </select>
            <select value={period} onChange={e => setPeriod(e.target.value)} className="input w-auto">
              <option value="1mo">1 Month</option>
              <option value="3mo">3 Months</option>
              <option value="6mo">6 Months</option>
              <option value="1y">1 Year</option>
            </select>
            <Button variant="primary" onClick={runBacktest} disabled={loading}>
              {loading ? "Running..." : "Run Backtest"}
            </Button>
          </div>

          {error && <p className="text-sm text-[var(--loss)] mb-3">{error}</p>}

          {result && (
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-3">
              <Stat label="Net Return" value={`${(result.net_return_pct || 0).toFixed(2)}%`} />
              <Stat label="Total Trades" value={result.total_trades || 0} />
              <Stat label="Win Rate" value={`${(result.win_rate || 0).toFixed(1)}%`} />
              <Stat label="Max Drawdown" value={`${(result.max_drawdown_pct || 0).toFixed(2)}%`} />
            </div>
          )}

          <p className="text-xs text-[var(--text-3)]">
            Backtests use isolated virtual portfolios and never modify your live paper-trading balance.
          </p>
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
