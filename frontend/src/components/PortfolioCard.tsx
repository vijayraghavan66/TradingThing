"use client"

import { usePortfolio } from '@/contexts/PortfolioContext'
import { formatCurrency } from '@/lib/utils'

export default function PortfolioCard() {
  const { portfolio, isLoading } = usePortfolio()

  if (!portfolio) {
    return <div className="p-4 bg-dark-900 rounded-lg animate-pulse">Loading...</div>
  }

  return (
    <div className="p-4 bg-dark-900 rounded-lg border border-dark-800">
      <div className="text-sm text-dark-400 mb-1">Total Equity</div>
      <div className="text-2xl font-bold text-white mb-2">
        {formatCurrency(portfolio.cash_balance + portfolio.unrealized_pnl)}
      </div>
      
      <div className="grid grid-cols-2 gap-4 text-sm">
        <div>
          <div className="text-dark-400">Cash</div>
          <div className="font-semibold text-white">{formatCurrency(portfolio.cash_balance)}</div>
        </div>
        <div>
          <div className="text-dark-400">Unrealized P&L</div>
          <div className={`font-semibold ${portfolio.unrealized_pnl >= 0 ? 'text-profit' : 'text-loss'}`}>
            {portfolio.unrealized_pnl >= 0 ? '+' : ''}{formatCurrency(portfolio.unrealized_pnl)}
          </div>
        </div>
        <div>
          <div className="text-dark-400">Realized P&L</div>
          <div className={`font-semibold ${portfolio.realized_pnl >= 0 ? 'text-profit' : 'text-loss'}`}>
            {portfolio.realized_pnl >= 0 ? '+' : ''}{formatCurrency(portfolio.realized_pnl)}
          </div>
        </div>
        <div>
          <div className="text-dark-400">Total Trades</div>
          <div className="font-semibold text-white">{portfolio.total_trades}</div>
        </div>
      </div>
    </div>
  )
}
