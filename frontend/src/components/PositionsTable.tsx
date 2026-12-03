"use client"

import { usePortfolio } from '@/contexts/PortfolioContext'
import { formatCurrency } from '@/lib/utils'

export default function PositionsTable() {
  const { positions, isLoading } = usePortfolio()

  if (isLoading) {
    return (
      <div className="bg-dark-900 rounded-lg border border-dark-800 p-4">
        <div className="animate-pulse">Loading positions...</div>
      </div>
    )
  }

  if (!positions || positions.length === 0) {
    return (
      <div className="bg-dark-900 rounded-lg border border-dark-800 p-4">
        <h3 className="text-lg font-semibold text-white mb-4">Open Positions</h3>
        <div className="text-dark-400 text-center py-8">No open positions</div>
      </div>
    )
  }

  return (
    <div className="bg-dark-900 rounded-lg border border-dark-800">
      <div className="p-4 border-b border-dark-800">
        <h3 className="text-lg font-semibold text-white">Open Positions</h3>
      </div>
      
      <div className="overflow-x-auto">
        <table className="w-full">
          <thead className="bg-dark-950">
            <tr>
              <th className="px-4 py-3 text-left text-sm font-medium text-dark-400">Symbol</th>
              <th className="px-4 py-3 text-left text-sm font-medium text-dark-400">Side</th>
              <th className="px-4 py-3 text-right text-sm font-medium text-dark-400">Quantity</th>
              <th className="px-4 py-3 text-right text-sm font-medium text-dark-400">Avg Price</th>
              <th className="px-4 py-3 text-right text-sm font-medium text-dark-400">Current</th>
              <th className="px-4 py-3 text-right text-sm font-medium text-dark-400">Market Value</th>
              <th className="px-4 py-3 text-right text-sm font-medium text-dark-400">P&L</th>
              <th className="px-4 py-3 text-right text-sm font-medium text-dark-400">P&L %</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-dark-800">
            {positions.map((position) => (
              <tr key={position.id} className="hover:bg-dark-800/50">
                <td className="px-4 py-3 text-sm font-medium text-white">{position.symbol}</td>
                <td className="px-4 py-3">
                  <span className={`px-2 py-1 text-xs font-medium rounded ${
                    position.side === 'long' 
                      ? 'bg-green-500/20 text-green-400' 
                      : 'bg-red-500/20 text-red-400'
                  }`}>
                    {position.side.toUpperCase()}
                  </span>
                </td>
                <td className="px-4 py-3 text-sm text-right text-white">{position.quantity}</td>
                <td className="px-4 py-3 text-sm text-right text-white">{formatCurrency(position.average_price)}</td>
                <td className="px-4 py-3 text-sm text-right text-white">{formatCurrency(position.current_price)}</td>
                <td className="px-4 py-3 text-sm text-right text-white">{formatCurrency(position.market_value)}</td>
                <td className={`px-4 py-3 text-sm text-right font-semibold ${
                  position.unrealized_pnl >= 0 ? 'text-profit' : 'text-loss'
                }`}>
                  {position.unrealized_pnl >= 0 ? '+' : ''}{formatCurrency(position.unrealized_pnl)}
                </td>
                <td className={`px-4 py-3 text-sm text-right font-semibold ${
                  position.unrealized_pnl_percent >= 0 ? 'text-profit' : 'text-loss'
                }`}>
                  {position.unrealized_pnl_percent >= 0 ? '+' : ''}{position.unrealized_pnl_percent.toFixed(2)}%
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
