const API_BASE = process.env.NEXT_PUBLIC_API_URL || '/api'

async function fetchAPI(path: string, options?: RequestInit) {
  const res = await fetch(`${API_BASE}${path}`, options)
  if (!res.ok) {
    const text = await res.text().catch(() => '')
    throw new Error(`API ${res.status}: ${text}`)
  }
  return res.json()
}

// Portfolio
export function getPortfolio() {
  return fetchAPI('/portfolio')
}
export function resetPortfolio() {
  return fetchAPI('/portfolio/reset')
}

// Market data
export function getMarketPrices(symbols?: string) {
  const qs = symbols ? `?symbols=${encodeURIComponent(symbols)}` : ''
  return fetchAPI(`/market/prices${qs}`)
}
export function getHistoricalData(symbol: string, period = '1mo', interval = '1d') {
  return fetchAPI(`/market/historical?symbol=${symbol}&period=${period}&interval=${interval}`)
}
export function getSymbols() {
  return fetchAPI('/market/symbols')
}

// Upstox
export function getUpstoxStatus() {
  return fetchAPI('/market/upstox/status')
}
export function verifyUpstoxAuth() {
  return fetchAPI('/market/upstox/verify', { method: 'POST' })
}
export function setAnalyticsToken(token: string) {
  return fetchAPI('/market/upstox/set-token', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token_value: token }),
  })
}

// Orders
export function createOrder(data: { symbol: string; side: string; quantity: number; order_type?: string }) {
  return fetchAPI('/orders', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
}
export function getOrders() {
  return fetchAPI('/orders')
}

// Analytics
export function getPnLChart(days = 30) {
  return fetchAPI(`/analytics/pnl?days=${days}`)
}
export function getTradeHistory() {
  return fetchAPI('/analytics/trades')
}
export function getStrategyLeaderboard() {
  return fetchAPI('/analytics/leaderboard')
}
export function getRiskMetrics() {
  return fetchAPI('/analytics/risk')
}

// Strategies
export function analyzeStrategy(strategyType: string, symbol: string, period = '1mo') {
  return fetchAPI('/strategies/analyze', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ strategy_type: strategyType, symbol, period }),
  })
}

// Mode
export function getDataMode() {
  return fetchAPI('/market/mode')
}
export function setDataMode(mode: string) {
  return fetchAPI(`/market/mode?mode=${mode}`, { method: 'POST' })
}
