import { homedir } from 'node:os'
import { join } from 'node:path'
import { readFileSync } from 'node:fs'
import { DatabaseSync } from 'node:sqlite'
import { isSwingId, type SwingHome } from '@/lib/swing-home'

export const runtime = 'nodejs'
export const dynamic = 'force-dynamic'

const dirs = {
  'nse-trend': 'swing-forward-nse',
  'nse-sector': 'swing-forward-nse-sector-v1',
  'kraken-breakout': 'swing-forward-kraken',
} as const
const headers = { 'Cache-Control': 'no-store' }
const unit = (value: unknown) => Number(value) / 1_000_000

export async function GET(request: Request) {
  const id = new URL(request.url).searchParams.get('book')
  if (!isSwingId(id)) return Response.json({ error: 'Unknown swing portfolio' }, { status: 404, headers })
  const dir = join(homedir(), 'Library/Application Support/PaperTrade', dirs[id])
  try {
    const db = new DatabaseSync(join(dir, 'swing.sqlite3'), { readOnly: true })
    try {
      db.exec('PRAGMA query_only=ON; PRAGMA busy_timeout=500; BEGIN')
      let snapshot = null
      try { snapshot = JSON.parse(readFileSync(join(dir, 'status.json'), 'utf8')) } catch { /* No heartbeat. */ }
      const asOf = Date.now() / 1000
      const status = snapshot?.paper_only === true && Number.isFinite(snapshot.at) && snapshot.at <= asOf
        ? { at: snapshot.at, quotes: Number(snapshot.quotes), error: typeof snapshot.error === 'string' ? snapshot.error : null,
            due: Number.isFinite(snapshot.next_pending?.at(-1)?.[1]) ? snapshot.next_pending.at(-1)[1] : null,
            eligible: Number.isFinite(snapshot.eligible_at_last_rebalance) ? snapshot.eligible_at_last_rebalance : null }
        : null
      const capital = id === 'kraken-breakout' ? 1000 : 100000
      const balance = db.prepare("SELECT balance FROM cash WHERE book='strategy'").get()
      if (!balance) throw new Error('Book unavailable')
      const cash = unit(balance.balance)
      const positions = db.prepare("SELECT symbol, qty, cost FROM position WHERE book='strategy' ORDER BY symbol").all()
        .map(p => ({ symbol: String(p.symbol), qty: String(p.qty), basis: unit(p.cost) }))
      const totals = db.prepare("SELECT count(*) fills, count(pnl) closes, coalesce(sum(pnl),0) pnl, coalesce(sum(fee),0) fees FROM fills WHERE book='strategy'").get()!
      const plans = db.prepare("SELECT due, created, origin, state, target FROM plans WHERE book='strategy' ORDER BY due DESC LIMIT 25").all()
        .map(p => ({ due: Number(p.due), created: Number(p.created), origin: String(p.origin), state: String(p.state), target: JSON.parse(String(p.target)) as string[] }))
      const fills = db.prepare("SELECT id, due, at, symbol, side, quantity, price, fee, pnl FROM fills WHERE book='strategy' ORDER BY id DESC LIMIT 50").all()
        .map(f => ({ id: Number(f.id), due: Number(f.due), at: Number(f.at), symbol: String(f.symbol), side: String(f.side), quantity: String(f.quantity), price: Number(f.price), fee: unit(f.fee), pnl: f.pnl === null ? null : unit(f.pnl) }))
      const points = db.prepare("SELECT at,equity FROM checkpoints WHERE book='strategy' ORDER BY at DESC LIMIT 10080").all().reverse()
        .map(p => ({ at: Number(p.at), equity: unit(p.equity) }))
      const mark = snapshot?.books?.strategy
      const current = status && status.at >= asOf - 90 && mark && mark.cash === balance.balance && mark.positions === positions.length && mark.fills === totals.fills
        && (mark.plan?.due ?? null) === (plans[0]?.due ?? null) && (mark.plan?.state ?? null) === (plans[0]?.state ?? null)
      const equity = !positions.length ? cash : current && Number.isFinite(mark.equity) ? unit(mark.equity) : null
      const result: SwingHome = { capital, cash, equity, realized: unit(totals.pnl), fees: unit(totals.fees),
        drawdown: current && Number.isFinite(mark.sampled_drawdown) ? mark.sampled_drawdown : null,
        closes: Number(totals.closes), fillCount: Number(totals.fills), positions, fills, plans, points, status, asOf }
      return Response.json(result, { headers })
    } finally { db.close() }
  } catch {
    return Response.json({ error: 'Swing ledger temporarily unavailable' }, { status: 503, headers })
  }
}
