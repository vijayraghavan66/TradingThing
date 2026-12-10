"use client"

import { useEffect, useState } from 'react'

type Book = {
  name: string; currency: string; equity: number | null; cash: number; net: number | null
  realized: number; fees: number; fills: number; closes: number; benchmark: boolean
  positions: {symbol: string; quantity: string}[]
  trades: {symbol: string; side: string; quantity: string; price: string; fee: number; pnl: number | null; at: number}[]
}
type Lane = {name: string; books: Book[]; error?: string}

export default function PaperLedgerSummary() {
  const [lanes, setLanes] = useState<Lane[]>([])
  const [error, setError] = useState(false)
  useEffect(() => {
    const ctl = new AbortController()
    const load = async () => {
      if (document.hidden) return
      try {
        const response = await fetch('/api/experiments', { signal: ctl.signal, cache: 'no-store' })
        if (!response.ok) throw new Error('Ledger service unavailable')
        const snapshot = await response.json()
        if (!ctl.signal.aborted) { setLanes(snapshot.lanes); setError(false) }
      } catch { if (!ctl.signal.aborted) setError(true) }
    }
    void load()
    const timer = setInterval(load, 30_000)
    return () => { clearInterval(timer); ctl.abort() }
  }, [])
  return <section className="space-y-3" aria-label="Paper ledger performance">
    <h2 className="text-lg font-semibold">Paper ledger performance</h2>
    <p>Includes simulated fees. Open positions without a current executable mark are not counted as zero.</p>
    {error && <p role="alert">Ledger refresh failed; displayed values may be stale.</p>}
    {!lanes.length && !error && <p>Loading experimental ledgers…</p>}
    {lanes.map(lane => <details key={lane.name} className="border-t py-2">
      <summary>{lane.name} · {lane.books.length} books</summary>
      {lane.error && <p role="alert">{lane.error}</p>}
      {lane.books.map(book => {
        const money = (value: number | null) => value === null ? 'Unavailable' : new Intl.NumberFormat(undefined, { style: 'currency', currency: book.currency }).format(value)
        return <article key={book.name} className="space-y-1 py-2">
          <h3>{book.name}{book.benchmark ? ' (passive benchmark)' : ''}</h3>
          <p>Equity {money(book.equity)} · Cash {money(book.cash)} · Net P&amp;L {money(book.net)}</p>
          <p>Realized {money(book.realized)} · Fees {money(book.fees)} · {book.fills} fills · {book.closes} closes</p>
          <p>Holdings: {book.positions.map(p => `${p.symbol} × ${p.quantity}`).join(', ') || 'None'}</p>
          {book.trades.length > 0 && <ul aria-label="Recent fills">{book.trades.map((t, i) => <li key={`${t.at}-${i}`}>
            {new Date(t.at * 1000).toLocaleString()} · {t.side} {t.quantity} {t.symbol} @ {t.price} · Fee {money(t.fee)}{t.pnl !== null && ` · Net ${money(t.pnl)}`}
          </li>)}</ul>}
        </article>
      })}
    </details>)}
  </section>
}
