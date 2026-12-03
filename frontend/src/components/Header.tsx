"use client"

import { usePortfolio } from '@/contexts/PortfolioContext'
import { formatCurrency } from '@/lib/utils'

interface HeaderProps {
  autoTraderRunning?: boolean
  dataMode?: string
  upstoxConnected?: boolean
}

export default function Header({ autoTraderRunning, dataMode, upstoxConnected }: HeaderProps) {
  const { portfolio } = usePortfolio()

  const statusLabel = dataMode === 'live'
    ? (upstoxConnected ? 'Live' : 'Disconnected')
    : dataMode === 'historical' ? 'Historical' : 'Replay'

  const statusColor = dataMode === 'live'
    ? (upstoxConnected ? 'bg-green-500/20 text-green-400' : 'bg-red-500/20 text-red-400')
    : 'bg-yellow-500/20 text-yellow-400'

  return (
    <header className="bg-dark-900 border-b border-dark-800 sticky top-0 z-50">
      <div className="container mx-auto px-4 py-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center space-x-4">
            <h1 className="text-2xl font-bold text-white">
              📈 Paper Trading Platform
            </h1>
            <span className={`px-2 py-1 text-xs font-medium rounded-full ${statusColor}`}>
              {statusLabel}
            </span>
            {autoTraderRunning && (
              <span className="px-2 py-1 text-xs font-medium bg-primary-500/20 text-primary-400 rounded-full">
                🤖 Auto
              </span>
            )}
          </div>

          <div className="flex items-center space-x-6">
            <div className="text-right">
              <div className="text-sm text-dark-400">Virtual Capital</div>
              <div className="text-lg font-semibold text-white">
                {portfolio ? formatCurrency(portfolio.current_capital) : '₹0'}
              </div>
            </div>

            <div className="text-right">
              <div className="text-sm text-dark-400">Total Return</div>
              <div className={`text-lg font-semibold ${
                portfolio && portfolio.return_percent >= 0
                  ? 'text-profit'
                  : 'text-loss'
              }`}>
                {portfolio ? `${portfolio.return_percent >= 0 ? '+' : ''}${portfolio.return_percent.toFixed(2)}%` : '0.00%'}
              </div>
            </div>
          </div>
        </div>
      </div>
    </header>
  )
}
