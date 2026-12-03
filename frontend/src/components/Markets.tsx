"use client"

import { useState, useEffect, useCallback } from "react"
import { Card, CardHeader, CardContent } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { StatusDot } from "@/components/ui/status-dot"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import CandlestickChart from "@/components/CandlestickChart"
import { getMarketPrices } from "@/lib/api"
import { Search } from "lucide-react"
import { clsx } from "clsx"

const WATCHLIST = ["RELIANCE.NS","JSWSTEEL.NS","TATASTEEL.NS","INFY.NS","HDFCBANK.NS","ICICIBANK.NS","SBIN.NS","BHARTIARTL.NS","ITC.NS","TCS.NS","WIPRO.NS","AXISBANK.NS", "KOTAKBANK.NS","LT.NS","HCLTECH.NS","SUNPHARMA.NS","MARUTI.NS","TITAN.NS","ASIANPAINT.NS","NESTLEIND.NS"]

const CRYPTO = ["BTC/USD","ETH/USD","SOL/USD","DOGE/USD","ADA/USD","DOT/USD","LINK/USD","XRP/USD","LTC/USD"]

export default function Markets({ market: mkt }: { market: 'nse' | 'crypto' }) {
  const [prices, setPrices] = useState<Record<string, number | null>>({})
  const [source, setSource] = useState("")
  const [selected, setSelected] = useState(mkt === 'nse' ? 'RELIANCE.NS' : 'BTC/USD')
  const [cq, setCq] = useState<Record<string, number | null>>({})
  const [search, setSearch] = useState("")
  const [loading, setLoading] = useState(true)

  const fetchAll = useCallback(async () => {
    try {
      const data = await getMarketPrices(WATCHLIST.join(","))
      setPrices(data.prices || {})
      setSource(data.source || "")
    } catch (_) {} finally { setLoading(false) }
  }, [])

  useEffect(() => {
    if (mkt !== "crypto") return
    const run = async () => {
      if (document.hidden) return
      try {
        const r = await fetch("/api/crypto/prices"); const d = await r.json()
        setCq(Object.fromEntries(Object.entries(d.quotes || {}).map(([k, v]: any) => [k, v.last_price ?? null])))
      } catch (e) { console.error("crypto prices failed", e) }
    }
    run(); const i = setInterval(run, 5000); return () => clearInterval(i)
  }, [mkt])

  useEffect(() => { if (mkt !== 'nse') return; fetchAll(); const i = setInterval(() => { if (!document.hidden) void fetchAll() }, 30000); return () => clearInterval(i) }, [fetchAll,mkt])

  const list = mkt === "nse" ? WATCHLIST : CRYPTO
  const filtered = list.filter(s => !search || s.toLowerCase().includes(search.toLowerCase()))

  return (
    <div className="terminal-markets">
      <Card className="min-w-0">
        <CardHeader>
          <h2 className="text-sm font-semibold">Market Scanner</h2>
          <div className="flex items-center gap-2">
            <span className="text-xs text-[var(--text-3)]">{mkt==='crypto' ? 'Kraken · 5s snapshots' : `${source || 'Awaiting source'} · 30s snapshots`}</span>
          </div>
        </CardHeader>
        <CardContent>
          <div className="flex gap-2 mb-3">
            <div className="relative flex-1">
              <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-3)]" />
              <input
                type="text"
                value={search}
                onChange={e => setSearch(e.target.value)}
                placeholder="Filter symbols..."
                className="input pl-8"
              />
            </div>
          </div>
          <div className="overflow-auto max-h-[420px]">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th className="text-right">LTP</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map(sym => (
                  <tr
                    key={sym}
                    onClick={() => setSelected(sym)}
                    className={clsx("cursor-pointer", selected === sym && "bg-[var(--accent)]/5")}
                  >
                    <td className="font-medium"><button type="button" className="terminal-symbol" aria-pressed={selected===sym} onClick={()=>setSelected(sym)}>{sym.replace(".NS","")}</button></td>
                    <td className="text-right tabular-nums font-mono">
                      {mkt === "crypto" ? (cq[sym] != null ? `$${cq[sym]!.toLocaleString(undefined,{maximumFractionDigits:6})}` : "—") : (prices[sym] != null ? `₹${prices[sym]!.toFixed(2)}` : "—")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </CardContent>
      </Card>

      <Card className="min-w-0">
        <CardHeader>
          <h2 className="text-sm font-semibold">{selected.replace(".NS","")} Chart</h2>
        </CardHeader>
        <CardContent>
          <CandlestickChart key={selected} symbol={selected} period="1mo" interval="1d" />
        </CardContent>
      </Card>
    </div>
  )
}
