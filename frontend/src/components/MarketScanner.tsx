"use client"

"use client"

import { useEffect, useState, useCallback } from 'react'
import { getMarketPrices } from '@/lib/api'
import { StatusDot } from '@/components/ui/status-dot'
import { clsx } from 'clsx'

interface PriceData { [key: string]: number | null }

const WATCHLIST = ['RELIANCE.NS','TATASTEEL.NS','INFY.NS','HDFCBANK.NS','ICICIBANK.NS','SBIN.NS','BHARTIARTL.NS','ITC.NS']

export default function MarketScanner() {
  const [prices, setPrices] = useState<PriceData>({})
  const [source, setSource] = useState('')
  const [isLoading, setIsLoading] = useState(true)
  const [stale, setStale] = useState(false)

  const fetchPrices = useCallback(async () => {
    try {
      const data = await getMarketPrices(WATCHLIST.join(','))
      setPrices(data.prices || {})
      setSource(data.source || '')
      setStale(data.stale !== false)
    } catch (_) {} finally { setIsLoading(false) }
  }, [])

  useEffect(() => {
    fetchPrices()
    const interval = setInterval(fetchPrices, 30000)
    return () => clearInterval(interval)
  }, [fetchPrices])

  return (
    <div className="rounded-lg border border-[var(--border-1)] bg-[var(--surface-1)]">
      <div className="p-3 border-b border-[var(--border-1)] flex items-center justify-between">
        <h3 className="text-sm font-semibold text-[var(--text-1)]">Market Scanner</h3>
        <div className="flex items-center gap-2">
          <StatusDot status={stale ? "warn" : "ok"} pulse={!stale} />
          <span className="text-xs text-[var(--text-3)]">
            {source || '—'} {stale ? '(stale)' : ''}
          </span>
        </div>
      </div>
      
      <div className="overflow-x-auto">
        <table className="w-full">
          <thead className="bg-[var(--surface-2)]">
            <tr>
              <th className="px-3 py-2 text-left text-xs font-medium text-[var(--text-3)] uppercase tracking-wide">Symbol</th>
              <th className="px-3 py-2 text-right text-xs font-medium text-[var(--text-3)] uppercase tracking-wide">Price</th>
              <th className="px-3 py-2 text-right text-xs font-medium text-[var(--text-3)] uppercase tracking-wide">Source</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--border-1)]">
            {isLoading ? (
              <tr><td colSpan={3} className="px-3 py-6 text-center text-sm text-[var(--text-3)]">Loading market data...</td></tr>
            ) : (
              WATCHLIST.map((symbol) => (
                <tr key={symbol} className="hover:bg-[var(--surface-2)] transition-colors">
                  <td className="px-3 py-2.5 text-sm font-medium text-[var(--text-1)]">
                    {symbol.replace('.NS', '')}
                  </td>
                  <td className="px-3 py-2.5 text-sm text-right tabular-nums font-mono text-[var(--text-1)]">
                    {prices[symbol] ? `\u20B9${prices[symbol]!.toFixed(2)}` : '—'}
                  </td>
                  <td className="px-3 py-2.5 text-sm text-right">
                    {prices[symbol] ? (
                      <span className={clsx(
                        "inline-flex items-center gap-1 px-2 py-0.5 text-xs font-medium rounded-full",
                        stale ? "bg-[var(--warning)]/10 text-[var(--warning)]" : "bg-[var(--profit)]/10 text-[var(--profit)]"
                      )}>
                        <span className={clsx("w-1.5 h-1.5 rounded-full", stale ? "bg-[var(--warning)]" : "bg-[var(--profit)]", !stale && "pulse-dot")} />
                        {stale ? 'Delayed' : source.includes('upstox') ? 'Upstox' : 'Live'}
                      </span>
                    ) : (
                      <span className="inline-flex items-center px-2 py-0.5 text-xs font-medium bg-[var(--surface-3)] text-[var(--text-3)] rounded-full">
                        N/A
                      </span>
                    )}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}
