import { equitySegments, isSwingId, swingPhase, type SwingHome, type SwingPlan } from '@/lib/swing-home'

const empty: SwingHome = {
  capital: 1000, cash: 1000, equity: 1000, realized: 0, fees: 0, drawdown: 0,
  closes: 0, fillCount: 0, positions: [], fills: [], plans: [], points: [],
  status: { at: 1000, quotes: 12, error: null, due: null, eligible: null }, asOf: 1001,
}
const plan: SwingPlan = { due: 1000, created: 1001, origin: '2026-12-09', state: 'complete', target: [] }

it('allowlists only the three strategy IDs', () => {
  expect(isSwingId('nse-sector')).toBe(true)
  expect(isSwingId('../../paper_trading.db')).toBe(false)
  expect(isSwingId('toString')).toBe(false)
})

it('distinguishes waiting, due, missed and explicitly empty plans', () => {
  expect(swingPhase(empty)).toMatch(/Waiting for scheduled/)
  const status = { ...empty.status!, due: 1000 }
  expect(swingPhase({ ...empty, status })).toMatch(/Evaluation due/)
  expect(swingPhase({ ...empty, status: { ...status, at: 1900 }, asOf: 1901 })).toMatch(/no plan recorded/)
  expect(swingPhase({ ...empty, status: { ...status, eligible: 0 }, plans: [plan] })).toMatch(/No eligible opportunities/)
  expect(swingPhase({ ...empty, status: { ...status, error: 'provider_rate_limited' } })).toMatch(/Blocked/)
})

it('does not present a queued exit or active plan as a fill', () => {
  expect(swingPhase({ ...empty, plans: [{ ...plan, state: 'exit_pending' }] })).toMatch(/Exit pending/)
  expect(swingPhase({ ...empty, plans: [{ ...plan, state: 'active' }] })).toMatch(/paper execution pending/)
  expect(swingPhase({ ...empty, asOf: 1200 })).toMatch(/status unavailable/)
  const fill = { id: 1, due: 1000, at: 1001, symbol: 'XBTUSD', side: 'BUY', quantity: '0.001', price: 50000, fee: 1, pnl: null }
  expect(swingPhase({ ...empty, plans: [plan], fills: [fill] })).toBe('Paper execution recorded')
})

it('does not draw a line through unobserved valuation intervals', () => {
  const points = [0, 60, 180, 240].map(at => ({ at, equity: 1000 }))
  expect(equitySegments(points)).toEqual([points.slice(0, 2), points.slice(2)])
})
