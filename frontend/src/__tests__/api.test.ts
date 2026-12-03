import { getPortfolio, getMarketPrices, getHistoricalData } from '@/lib/api'

describe('API Functions', () => {
  beforeEach(() => {
    global.fetch = jest.fn()
  })

  afterEach(() => {
    jest.resetAllMocks()
  })

  it('should fetch portfolio successfully', async () => {
    const mockData = {
      portfolio: {
        id: 1,
        initial_capital: 100000,
        current_capital: 100000,
        cash_balance: 100000,
        unrealized_pnl: 0,
        realized_pnl: 0,
        total_trades: 0,
        return_percent: 0,
        max_drawdown: 0,
      },
      positions: [],
      total_equity: 100000,
    }

    ;(global.fetch as jest.Mock).mockResolvedValueOnce({
      ok: true,
      json: async () => mockData,
    })

    const result = await getPortfolio()
    expect(result).toEqual(mockData)
    expect(global.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/api/portfolio'),
      undefined
    )
  })

  it('should fetch market prices successfully', async () => {
    const mockData = {
      prices: { 'RELIANCE.NS': 1369.1, 'TATASTEEL.NS': 163.02 },
      timestamp: '2026-12-01T10:21:32.077582',
    }

    ;(global.fetch as jest.Mock).mockResolvedValueOnce({
      ok: true,
      json: async () => mockData,
    })

    const result = await getMarketPrices()
    expect(result).toEqual(mockData)
  })

  it('should handle API errors', async () => {
    ;(global.fetch as jest.Mock).mockResolvedValueOnce({
      ok: false,
      status: 500,
      text: async () => 'Internal Server Error',
    })

    await expect(getPortfolio()).rejects.toThrow('API 500: Internal Server Error')
  })
})
