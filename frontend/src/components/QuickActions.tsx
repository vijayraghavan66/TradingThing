"use client"

import { useState } from 'react'
import { createOrder, getMarketPrices } from '@/lib/api'
import { usePortfolio } from '@/contexts/PortfolioContext'

const COMMON_SYMBOLS = ['RELIANCE.NS', 'TATASTEEL.NS', 'INFY.NS', 'HDFCBANK.NS', 'ICICIBANK.NS']

export default function QuickActions() {
  const { refresh } = usePortfolio()
  const [symbol, setSymbol] = useState('RELIANCE.NS')
  const [quantity, setQuantity] = useState(10)
  const [side, setSide] = useState<'buy' | 'sell'>('buy')
  const [isLoading, setIsLoading] = useState(false)
  const [message, setMessage] = useState('')

  const handleOrder = async () => {
    setIsLoading(true)
    setMessage('')
    
    try {
      const result = await createOrder({ symbol, side, quantity, order_type: 'market' })
      setMessage(`Order ${result.success ? 'placed' : 'rejected'}: ${result.message}`)
      if (result.success) {
        refresh()
      }
    } catch (error: any) {
      setMessage(`Error: ${error.message}`)
    } finally {
      setIsLoading(false)
    }
  }

  return (
    <div className="bg-dark-900 rounded-lg border border-dark-800 p-4">
      <h3 className="text-lg font-semibold text-white mb-4">Quick Trade</h3>
      
      <div className="space-y-4">
        {/* Symbol Selection */}
        <div>
          <label className="block text-sm text-dark-400 mb-2">Symbol</label>
          <select
            value={symbol}
            onChange={(e) => setSymbol(e.target.value)}
            className="w-full px-3 py-2 bg-dark-950 border border-dark-800 rounded-lg text-white focus:outline-none focus:border-primary-500"
          >
            {COMMON_SYMBOLS.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
        </div>

        {/* Side Selection */}
        <div className="grid grid-cols-2 gap-2">
          <button
            onClick={() => setSide('buy')}
            className={`px-4 py-2 rounded-lg font-medium transition-colors ${
              side === 'buy'
                ? 'bg-profit text-white'
                : 'bg-dark-800 text-dark-400 hover:bg-dark-700'
            }`}
          >
            Buy
          </button>
          <button
            onClick={() => setSide('sell')}
            className={`px-4 py-2 rounded-lg font-medium transition-colors ${
              side === 'sell'
                ? 'bg-loss text-white'
                : 'bg-dark-800 text-dark-400 hover:bg-dark-700'
            }`}
          >
            Sell
          </button>
        </div>

        {/* Quantity */}
        <div>
          <label className="block text-sm text-dark-400 mb-2">Quantity</label>
          <input
            type="number"
            value={quantity}
            onChange={(e) => setQuantity(parseInt(e.target.value) || 0)}
            min="1"
            className="w-full px-3 py-2 bg-dark-950 border border-dark-800 rounded-lg text-white focus:outline-none focus:border-primary-500"
          />
        </div>

        {/* Submit */}
        <button
          onClick={handleOrder}
          disabled={isLoading}
          className={`w-full px-4 py-2 rounded-lg font-medium transition-colors ${
            side === 'buy'
              ? 'bg-profit hover:bg-green-600'
              : 'bg-loss hover:bg-red-600'
          } text-white disabled:opacity-50`}
        >
          {isLoading ? 'Processing...' : `${side.toUpperCase()} ${quantity} ${symbol}`}
        </button>

        {/* Message */}
        {message && (
          <div className={`text-sm p-2 rounded ${
            message.includes('Error') ? 'bg-red-500/20 text-red-400' : 'bg-green-500/20 text-green-400'
          }`}>
            {message}
          </div>
        )}
      </div>
    </div>
  )
}
