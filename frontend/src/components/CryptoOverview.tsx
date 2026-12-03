"use client"

import { useEffect, useState } from "react"
import CandlestickChart from "./CandlestickChart"

const api = process.env.NEXT_PUBLIC_API_URL || "/api"
const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" })

export default function CryptoOverview({ running, enabled }: { running: boolean; enabled: boolean }) {
  const [state, setState] = useState<any>(null)
  const [fills, setFills] = useState<any[]>([])
  const [symbol, setSymbol] = useState("BTC/USD")
  const [error, setError] = useState("")
  useEffect(() => {
    const controller = new AbortController()
    let pending = false
    async function load() {
      if (document.hidden || pending) return
      pending = true
      try {
        const [portfolio, trades] = await Promise.all(["portfolio", "trades"].map(async path => {
          const r = await fetch(`${api}/crypto/${path}`, { signal: controller.signal })
          if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`)
          return r.json()
        }))
        setState(portfolio); setFills(trades.trades); setError("")
      } catch (e) {
        if (!controller.signal.aborted) setError(String(e))
      } finally { pending = false }
    }
    void load()
    const timer = setInterval(load, 10000)
    document.addEventListener("visibilitychange", load)
    return () => { controller.abort(); clearInterval(timer); document.removeEventListener("visibilitychange", load) }
  }, [])
  const p = state?.portfolio
  return <section className="space-y-4" aria-label="Crypto portfolio">
    <h2 className="text-lg font-semibold">Crypto portfolio · USD</h2>
    <p>Autonomous entries: {running ? "Scanning" : enabled ? "Waiting" : "Disabled"}</p>
    {error && <p role="status">Portfolio refresh failed — {error}</p>}
    {p && <dl className="grid grid-cols-2 sm:grid-cols-5 gap-3 tabular-nums">
      {[["Equity", p.total_equity], ["Cash", p.cash_balance], ["Net P&L", p.net_pnl], ["Realized", p.realized_pnl], ["Unrealized", p.unrealized_pnl]].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{usd.format(value)}</dd></div>)}
    </dl>}
    <label>Instrument <select value={symbol} onChange={e => setSymbol(e.target.value)}>
      {["BTC", "ETH", "SOL", "DOGE", "ADA", "DOT", "LINK", "XRP", "LTC"].map(s => <option key={s}>{s}/USD</option>)}
    </select></label>
    <CandlestickChart symbol={symbol} period="5d" interval="5m" />
    <h3>Open positions</h3>
    {state?.positions.length === 0 ? <p>No open positions.</p> : state?.positions.map((row: any) => <p key={row.id}>{row.symbol} · {row.quantity} · {usd.format(row.market_value)} · {usd.format(row.unrealized_pnl)} unrealized {row.valuation_stale ? "(stale)" : ""}</p>)}
    <h3>Recorded fills</h3>
    <p className="text-sm">The new fill ledger does not reconstruct legacy trade details.</p>
    {fills.slice(0, 15).map(row => <p key={row.id}>{row.side.toUpperCase()} {row.quantity} {row.symbol} at {usd.format(row.price)} · {row.origin} · fee {usd.format(row.fee)}</p>)}
  </section>
}
