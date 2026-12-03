"use client"

import { useEffect, useState } from 'react'

interface Trade {
  id: number
  symbol: string
  side: string
  quantity: number
  fill_price: number
  fill_value: number
  transaction_cost: number
  pnl: number | null
  trade_type: string
  strategy_name: string
  filled_at: string
}

export default function TradeHistory() {
  const [trades, setTrades] = useState<Trade[]>([])
  const [loading, setLoading] = useState(true)

  const apiUrl = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8001/api'

  const fetchTrades = async () => {
    try {
      const res = await fetch(`${apiUrl}/analytics/trades`)
      const data = await res.json()
      setTrades(data.trades || [])
    } catch (_) {} finally { setLoading(false) }
  }

  useEffect(() => {
    fetchTrades()
    const interval = setInterval(fetchTrades, 30000)
    return () => clearInterval(interval)
  }, [])

  if (loading) return <div className="bg-dark-900 rounded-lg border border-dark-800 p-4 text-dark-400">Loading trades...</div>
  if (trades.length === 0) return <div className="bg-dark-900 rounded-lg border border-dark-800 p-4 text-dark-400">No trades yet</div>

  return (
    <div className="bg-dark-900 rounded-lg border border-dark-800 overflow-hidden">
      <div className="p-4 border-b border-dark-800">
        <h3 className="text-lg font-semibold text-white">Trade History</h3>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-dark-950 text-dark-400">
            <tr>
              <th className="px-3 py-2 text-left">Symbol</th>
              <th className="px-3 py-2 text-left">Side</th>
              <th className="px-3 py-2 text-right">Qty</th>
              <th className="px-3 py-2 text-right">Price</th>
              <th className="px-3 py-2 text-right">Cost</th>
              <th className="px-3 py-2 text-right">P&L</th>
              <th className="px-3 py-2 text-left">Time</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-dark-800">
            {trades.slice(0, 50).map(t => (
              <tr key={t.id} className="hover:bg-dark-800/30">
                <td className="px-3 py-2 text-white font-medium">{t.symbol?.replace('.NS', '')}</td>
                <td className="px-3 py-2">
                  <span className={`px-1.5 py-0.5 text-xs rounded font-medium ${
                    t.side === 'buy' ? 'bg-green-500/20 text-green-400' : 'bg-red-500/20 text-red-400'
                  }`}>{t.side?.toUpperCase()}</span>
                </td>
                <td className="px-3 py-2 text-right text-dark-300">{t.quantity}</td>
                <td className="px-3 py-2 text-right text-white">₹{t.fill_price?.toFixed(2)}</td>
                <td className="px-3 py-2 text-right text-dark-400">₹{t.transaction_cost?.toFixed(2)}</td>
                <td className={`px-3 py-2 text-right ${(t.pnl || 0) >= 0 ? 'text-green-400' : 'text-red-400'}`}>
                  {t.pnl != null ? `₹${t.pnl.toFixed(2)}` : '-'}
                </td>
                <td className="px-3 py-2 text-dark-500 text-xs">
                  {t.filled_at ? new Date(t.filled_at).toLocaleString() : '-'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
