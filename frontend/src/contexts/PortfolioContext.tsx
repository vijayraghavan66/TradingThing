"use client"

import { createContext, useContext, useState, useEffect, ReactNode } from 'react'

interface Portfolio {
  id: number
  initial_capital: number
  current_capital: number
  cash_balance: number
  unrealized_pnl: number
  realized_pnl: number
  total_trades: number
  return_percent: number
  max_drawdown: number
}

interface Position {
  id: number
  symbol: string
  side: 'long' | 'short'
  quantity: number
  average_price: number
  current_price: number
  market_value: number
  unrealized_pnl: number
  unrealized_pnl_percent: number
}

interface PortfolioContextType {
  portfolio: Portfolio | null
  positions: Position[]
  totalEquity: number
  isLoading: boolean
  refresh: () => Promise<void>
  reset: () => Promise<void>
}

const PortfolioContext = createContext<PortfolioContextType | undefined>(undefined)

export function PortfolioProvider({ 
  children, 
}: { 
  children: ReactNode
}) {
  const [portfolio, setPortfolio] = useState<Portfolio | null>(null)
  const [positions, setPositions] = useState<Position[]>([])
  const [totalEquity, setTotalEquity] = useState<number>(0)
  const [isLoading, setIsLoading] = useState(false)

  const refresh = async () => {
    setIsLoading(true)
    try {
      const apiUrl = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8001/api'
      const res = await fetch(`${apiUrl}/portfolio`)
      const data = await res.json()
      setPortfolio(data.portfolio)
      setPositions(data.positions)
      setTotalEquity(data.total_equity)
    } catch (error) {
      console.error('Failed to refresh portfolio:', error)
    } finally {
      setIsLoading(false)
    }
  }

  const reset = async () => {
    try {
      const apiUrl = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8001/api'
      const res = await fetch(`${apiUrl}/portfolio/reset`)
      const data = await res.json()
      setPortfolio({
        id: 1,
        initial_capital: data.initial_capital,
        current_capital: data.initial_capital,
        cash_balance: data.initial_capital,
        unrealized_pnl: 0,
        realized_pnl: 0,
        total_trades: 0,
        return_percent: 0,
        max_drawdown: 0,
      })
      setPositions([])
      setTotalEquity(data.initial_capital)
    } catch (error) {
      console.error('Failed to reset portfolio:', error)
    }
  }

  // Initial fetch + auto-refresh every 30 seconds
  useEffect(() => {
    refresh()
    const interval = setInterval(refresh, 30000)
    return () => clearInterval(interval)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  return (
    <PortfolioContext.Provider value={{ portfolio, positions, totalEquity, isLoading, refresh, reset }}>
      {children}
    </PortfolioContext.Provider>
  )
}

export function usePortfolio() {
  const context = useContext(PortfolioContext)
  if (context === undefined) {
    throw new Error('usePortfolio must be used within a PortfolioProvider')
  }
  return context
}
