import { useEffect, useState } from 'react'

export type Market = 'nse' | 'crypto'
export const money = (market: Market, value?: number | null, signed = false) => value == null ? '—' : new Intl.NumberFormat(market === 'nse' ? 'en-IN' : 'en-US', { style: 'currency', currency: market === 'nse' ? 'INR' : 'USD', signDisplay: signed ? 'exceptZero' : 'auto' }).format(value)

export interface Holding { id: number; symbol: string; quantity: number; current_price: number; average_price: number; market_value: number; cost_basis: number; unrealized_pnl: number; entry_transaction_cost: number; valuation_stale?: boolean; valuation_timestamp?: string }
export interface Book { portfolio: { total_equity: number; holdings_value?: number; cash_balance: number; initial_capital: number; realized_pnl: number; unrealized_pnl: number; net_pnl: number; return_percent?: number; return_pct?: number; total_trades: number; total_entry_costs: number; total_exit_costs: number }; positions: Holding[]; valuation?: { status: 'fresh' | 'stale' | 'market_closed' | 'cash_only'; source: 'valuation_journal' | 'exchange_quotes' | 'stored_position_marks' | 'ledger'; as_of: number | null; stale: boolean; market_open: boolean | null } }
export interface Fill { id: number; symbol: string; side: string; quantity: number; filled_at: string; price?: number; fill_price?: number; fee?: number; transaction_cost?: number; origin?: string; strategy_name?: string; pnl?: number | null; realized_pnl?: number | null }
export const bookPath = (m: Market) => m === 'nse' ? '/portfolio' : '/crypto/portfolio'
export const fillsPath = (m: Market) => m === 'nse' ? '/analytics/trades' : '/crypto/trades'

export function useTerminalData<T>(path: string, interval = 30000) {
  const [state, setState] = useState<{ path: string; data?: T; error?: string }>({ path })
  useEffect(() => {
    let active = true
    let request: AbortController | undefined
    let timer: ReturnType<typeof setTimeout>
    async function load() {
      if (request || document.hidden) return
      const controller = new AbortController()
      request = controller
      try {
        const response = await fetch(`/api${path}`, { signal: controller.signal, cache: 'no-store' })
        if (!response.ok) throw new Error(`Request failed (${response.status})`)
        const data: T = await response.json()
        if (active) setState({ path, data })
      } catch (e) {
        if (active) setState(old => ({ path, data: old.path === path ? old.data : undefined, error: e instanceof Error ? e.message : 'Unavailable' }))
      } finally {
        request = undefined
        if (active) timer = setTimeout(load, interval)
      }
    }
    const visible = () => { if (!document.hidden) { clearTimeout(timer); void load() } }
    document.addEventListener('visibilitychange', visible)
    void load()
    return () => { active = false; request?.abort(); clearTimeout(timer); document.removeEventListener('visibilitychange', visible) }
  }, [path, interval])
  return state.path === path ? state : { path }
}
