export const swingNames = {
  'nse-trend': 'NSE volatility-scaled trend',
  'nse-sector': 'NSE sector-relative strength',
  'kraken-breakout': 'Kraken volume-confirmed breakout',
} as const
export type SwingId = keyof typeof swingNames
export const isSwingId = (value: string | null): value is SwingId => value !== null && Object.hasOwn(swingNames, value)
export type SwingPlan = { due: number; created: number; origin: string; state: string; target: string[] }
export type SwingStatus = { at: number; quotes: number; error: string | null; due: number | null; eligible: number | null }
export type SwingPoint = { at: number; equity: number }
export type SwingHome = {
  capital: number; cash: number; equity: number | null; realized: number; fees: number;
  drawdown: number | null; closes: number; fillCount: number;
  positions: { symbol: string; qty: string; basis: number }[];
  fills: { id: number; due: number; at: number; symbol: string; side: string; quantity: string; price: number; fee: number; pnl: number | null }[];
  plans: SwingPlan[]; points: SwingPoint[]; status: SwingStatus | null; asOf: number;
}

// The worker snapshot is not a trace: do not invent transient evaluation stages or rejection reasons.
export function swingPhase(book: SwingHome) {
  const { status, asOf, positions } = book
  if (!status || status.at + 90 < asOf || status.at > asOf) return 'Worker status unavailable'
  const plan = book.plans[0]
  const due = status.due
  if (plan && book.fills.some(fill => fill.due === plan.due && fill.at >= asOf - 30 && fill.at <= asOf)) return 'Paper execution recorded'
  if (plan?.state === 'exit_pending') return 'Exit pending · waiting for executable quotes'
  if (status.error) return 'Blocked · worker reported an error'
  if (due !== null && plan?.due !== due) {
    if (asOf >= due + 900) return 'Opening window elapsed · no plan recorded'
    if (asOf >= due) return 'Evaluation due · awaiting a recorded plan'
  }
  if (plan?.state === 'active') return 'Evaluated · paper execution pending'
  if (plan?.state === 'complete' && plan.target.length === 0 && positions.length === 0) return 'No eligible opportunities · staying in cash'
  if (plan?.state === 'window_closed') return 'Execution window closed · plan incomplete'
  return positions.length ? 'Holding · waiting for next scheduled evaluation' : 'Waiting for scheduled evaluation'
}

export function equitySegments(points: SwingPoint[]) {
  const segments: SwingPoint[][] = []
  for (const point of points) {
    const current = segments.at(-1)
    if (!current || point.at - current[current.length - 1].at > 90) segments.push([point])
    else current.push(point)
  }
  return segments
}
