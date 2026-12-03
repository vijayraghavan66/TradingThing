"use client"

import { Book, Fill, Market, bookPath, fillsPath, money, useTerminalData } from '@/lib/terminal'

export default function TerminalPositions({ market }: {market:Market}) {
  const {data,error} = useTerminalData<Book>(bookPath(market),10000)
  return <section className="work-panel"><div className="work-panel-head"><div><p className="terminal-eyebrow">{market==='nse'?'NSE / INR':'Kraken / USD'} · paper</p><h2>Open positions</h2></div></div>
    {error && <p role="status" className="terminal-note">{error}{data?' · Last received values':''}</p>}
    {!data?.positions.length && <p className="terminal-note">{data?'No open positions.':error?'Positions unavailable.':'Loading positions…'}</p>}
    {data?.positions.map(p=><details className="terminal-position" key={p.id}><summary><strong>{p.symbol}</strong><span>{p.quantity} units</span><span>{money(market,p.market_value)} value</span><span className={p.unrealized_pnl<0?'loss-text':'profit-text'}>{money(market,p.unrealized_pnl,true)} unrealized</span></summary><dl className="terminal-detail">{[['Average entry',money(market,p.average_price)],['Current mark',money(market,p.current_price)],['Cost basis',money(market,p.cost_basis)],['Entry costs',money(market,p.entry_transaction_cost)],['Valuation',p.valuation_stale?'Last stored mark · stale':p.valuation_timestamp??'Exchange time unavailable']].map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl></details>)}
  </section>
}

export function TerminalLedger({ market }: {market:Market}) {
  const {data,error} = useTerminalData<{trades:Fill[]}>(fillsPath(market))
  return <section className="work-panel"><div className="work-panel-head"><div><p className="terminal-eyebrow">{market==='nse'?'NSE / INR':'Kraken / USD'} · paper</p><h2>Executed fills</h2></div></div>
    {market==='crypto' && <p className="terminal-note">Only fills recorded since the ledger migration are itemized. Earlier activity remains aggregate-only.</p>}
    {error && <p role="status" className="terminal-note">{error}</p>}
    {!data?.trades.length ? <p className="terminal-note">{data?'No itemized fills.':error?'Ledger unavailable.':'Loading ledger…'}</p>:<div className="overflow-auto"><table className="data-table"><thead><tr><th>Instrument</th><th>Side</th><th>Quantity</th><th>Price</th><th>Costs</th><th>Realized</th><th>Origin / strategy</th><th>Time</th></tr></thead><tbody>{data.trades.map(t=><tr key={t.id}><td>{t.symbol}</td><td>{t.side.toUpperCase()}</td><td>{t.quantity}</td><td>{money(market,t.price??t.fill_price)}</td><td>{money(market,t.fee??t.transaction_cost)}</td><td>{money(market,t.realized_pnl??t.pnl,true)}</td><td>{t.origin??t.strategy_name??'Not recorded'}</td><td>{t.filled_at?new Date(/(?:Z|[+-]\d\d:\d\d)$/.test(t.filled_at)?t.filled_at:`${t.filled_at}Z`).toLocaleString():'—'}</td></tr>)}</tbody></table></div>}
  </section>
}
