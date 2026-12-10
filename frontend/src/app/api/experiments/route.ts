import { homedir } from 'node:os'
import { join } from 'node:path'
import { readFileSync } from 'node:fs'
import { DatabaseSync } from 'node:sqlite'

export const runtime = 'nodejs'
export const dynamic = 'force-dynamic'

const home = homedir()
const paper = join(home, 'Library/Application Support/PaperTrade')
const base = join(home, 'Projects/PaperTradingWebapp')
const pipeline = join(home, 'Projects/TradingThing-pipeline/backend/var')
const continuous = join(base, 'ml/artifacts/continuous')
const lanes = [
  ['Legacy', join(base, 'backend/shadow.db'), 'legacy', 'mixed'],
  ['Rotation', join(pipeline, 'nse-intraday/rotation.sqlite3'), 'legacy', 'nse'],
  ['Kraken models', join(continuous, 'model_paper.sqlite3'), 'model', 'kraken'],
  ['NSE delivery', join(pipeline, 'nse-model/nse_model_paper.sqlite3'), 'model', 'nse'],
  ['NSE intraday', join(pipeline, 'nse-intraday/intraday.sqlite3'), 'model', 'nse'],
  ['NSE consensus', join(pipeline, 'nse-ensemble/ensemble.sqlite3'), 'model', 'nse'],
  ['NSE cross-sectional', join(paper, 'nse-cross-section/portfolio.sqlite3'), 'model', 'nse'],
  ['NSE swing trend', join(paper, 'swing-forward-nse/swing.sqlite3'), 'swing', 'nse'],
  ['NSE swing sector', join(paper, 'swing-forward-nse-sector-v1/swing.sqlite3'), 'swing', 'nse'],
  ['Kraken swing breakout', join(paper, 'swing-forward-kraken/swing.sqlite3'), 'swing', 'kraken'],
] as const

type Row = Record<string, unknown>
type Mark = { equity?: number | string | null; cash?: number | string; positions?: unknown }
function readStatus(path: string) {
  try { return JSON.parse(readFileSync(join(path, '..', 'status.json'), 'utf8')) }
  catch { return null }
}

function inspect([lane, path, kind, market]: typeof lanes[number], legacyMarks: Row[], kraken: { books?: Row[] } | null) {
  const db = new DatabaseSync(path, { readOnly: true })
  try {
    db.exec('PRAGMA query_only=ON; PRAGMA busy_timeout=1000; BEGIN')
    const models = kind === 'model'
    const swing = kind === 'swing'
    const group = models ? 'model' : swing ? 'book' : 'name'
    const tables = models ? 'books' : swing ? 'cash' : 'portfolios'
    const positionTable = swing ? 'position' : 'positions'
    const keyCash = swing ? 'balance' : 'cash'
    const scale = kind === 'legacy' ? 1 : 1_000_000
    const money = (value: unknown) => Number(value) / scale
    const status = readStatus(path)
    const current = status && Number(status.updated_at ?? status.at) >= Date.now()/1000 - 90
    return db.prepare(`SELECT * FROM ${tables} ORDER BY ${group}`).all().map(b => {
      const name = String(b[group])
      const positions = db.prepare(`SELECT symbol, ${kind === 'legacy' || swing ? 'qty' : 'quantity'} AS quantity FROM ${positionTable} WHERE ${group}=? ORDER BY symbol`).all(name)
      const stats = db.prepare(`SELECT count(*) AS fills, count(CASE WHEN upper(side)='SELL' AND pnl IS NOT NULL THEN 1 END) AS closes,
        coalesce(sum(CASE WHEN upper(side)='SELL' THEN pnl END),0) AS net, coalesce(sum(fee),0) AS fees FROM fills WHERE ${group}=?`).get(name)!
      const column = models ? 'fills.at' : swing ? 'at' : 'ts'
      const fields = models ? 'f.symbol, fills.quantity, fills.price, fills.side, fills.fee, fills.pnl' : `symbol, ${swing ? 'quantity' : 'qty AS quantity'}, price, side, fee, pnl`
      const trades = db.prepare(`SELECT ${fields}, ${column} AS at FROM fills ${models ? 'JOIN forecasts f ON f.id=fills.forecast' : ''} WHERE fills.${group}=? ORDER BY fills.id DESC LIMIT 10`).all(name)
      const cash = money(b[keyCash]); const currency = (b.market ?? market) === 'nse' ? 'INR' : 'USD'
      const capital = kind === 'legacy' ? Number(b.capital) : currency === 'INR' ? 100_000 : 1_000
      const mark: Mark | undefined = lane === 'Legacy'
        ? legacyMarks.find(row => row.name === name && Array.isArray(row.stale_positions) && row.stale_positions.length === 0)
        : lane === 'Kraken models' ? kraken?.books?.find(row => row.model === name)
        : current ? (swing ? status.books?.[name] : status.books?.find((row: Row) => row.model === name)) : undefined
      // A snapshot is usable only for the same book state. Missing marks are never zero.
      const samePositions = typeof mark?.positions === 'number' ? mark.positions === positions.length
        : Array.isArray(mark?.positions) ? JSON.stringify(mark.positions.map(p => [p.symbol, String(p.quantity)]).sort()) === JSON.stringify(positions.map(p => [p.symbol, String(p.quantity)]).sort())
        : lane === 'Legacy' && legacyMarks.some(row => row.name === name && Number(row.open_positions) === positions.length)
      const equity = !positions.length ? cash : mark?.equity != null && money(mark.cash) === cash && samePositions ? money(mark.equity) : null
      return { name, currency, equity, cash, realized: money(stats.net), fees: money(stats.fees), net: equity === null ? null : equity-capital,
        closes: stats.closes, fills: stats.fills, positions, trades: trades.map(t => ({ ...t, fee: money(t.fee), pnl: t.pnl == null ? null : money(t.pnl) })), benchmark: swing && name !== 'strategy' }
    })
  } finally { db.close() }
}

export async function GET() {
  async function marks(path: string) {
    try {
      const response = await fetch(`${process.env.PAPERTRADE_API_ORIGIN || "http://127.0.0.1:8011"}/api/intel/${path}`, { cache: 'no-store', signal: AbortSignal.timeout(1500) })
      return response.ok ? await response.json() : null
    } catch { return null }
  }
  const [legacy, kraken] = await Promise.all([marks('shadow'), marks('model-paper')])
  return Response.json({ lanes: lanes.map(spec => {
    try { return { name: spec[0], books: inspect(spec, Array.isArray(legacy) ? legacy : [], kraken) } }
    catch { return { name: spec[0], error: 'Ledger temporarily unavailable', books: [] } }
  }) }, { headers: { 'Cache-Control': 'no-store' } })
}
