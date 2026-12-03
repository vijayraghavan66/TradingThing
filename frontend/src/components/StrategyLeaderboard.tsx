"use client"

import { getStrategyLeaderboard } from '@/lib/api'
import { useEffect, useState } from 'react'

interface Strategy {
  rank: number
  name: string
  strategy_type: string
  total_trades: number
  win_rate: number
  total_pnl: number
  profit_factor: number
  sharpe_ratio: number | null
  max_drawdown: number
}

export default function StrategyLeaderboard() {
  const [strategies, setStrategies] = useState<Strategy[]>([])
  const [isLoading, setIsLoading] = useState(true)

  useEffect(() => {
    const fetchData = async () => {
      try {
        const data = await getStrategyLeaderboard()
        setStrategies(data.leaderboard || [])
      } catch (error) {
        console.error('Failed to fetch leaderboard:', error)
      } finally {
        setIsLoading(false)
      }
    }

    fetchData()
  }, [])

  if (isLoading) {
    return (
      <div className="bg-dark-900 rounded-lg border border-dark-800 p-4">
        <div className="animate-pulse">Loading...</div>
      </div>
    )
  }

  return (
    <div className="bg-dark-900 rounded-lg border border-dark-800">
      <div className="p-4 border-b border-dark-800">
        <h3 className="text-lg font-semibold text-white">Strategy Leaderboard</h3>
      </div>
      
      <div className="p-4">
        {strategies.length === 0 ? (
          <div className="text-dark-400 text-center py-4">No strategy data available</div>
        ) : (
          <div className="space-y-3">
            {strategies.map((strategy) => (
              <div 
                key={strategy.name}
                className="p-3 bg-dark-950 rounded-lg border border-dark-800 hover:border-dark-700 transition-colors"
              >
                <div className="flex items-center justify-between mb-2">
                  <div className="flex items-center space-x-2">
                    <span className="text-sm font-medium text-dark-400">#{strategy.rank}</span>
                    <span className="font-semibold text-white">{strategy.name}</span>
                    <span className="px-2 py-0.5 text-xs font-medium bg-dark-800 text-dark-400 rounded">
                      {strategy.strategy_type}
                    </span>
                  </div>
                </div>
                
                <div className="grid grid-cols-2 gap-2 text-xs">
                  <div className="text-dark-400">Trades: {strategy.total_trades}</div>
                  <div className={`text-right ${strategy.win_rate >= 50 ? 'text-profit' : 'text-dark-400'}`}>
                    Win Rate: {strategy.win_rate.toFixed(1)}%
                  </div>
                  <div className={`text-dark-400 ${strategy.total_pnl >= 0 ? 'text-profit' : 'text-loss'}`}>
                    P&L: ₹{strategy.total_pnl.toFixed(2)}
                  </div>
                  <div className="text-right text-dark-400">
                    PF: {strategy.profit_factor.toFixed(2)}
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
