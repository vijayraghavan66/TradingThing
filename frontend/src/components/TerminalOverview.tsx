"use client"

import { Activity, ArrowUpRight } from 'lucide-react'
import { Book, Fill, Market, bookPath, fillsPath, money, useTerminalData } from '@/lib/terminal'
import PerformancePanel from './PerformancePanel'

export default function TerminalOverview({ market, engine, inspect }: { market: Market; engine: string; inspect: () => void }) {
  const { data, error } = useTerminalData<Book>(bookPath(market), 10000)
  const fills = useTerminalData<{ trades: Fill[] }>(fillsPath(market))
  const p = data?.portfolio
  const positions = data?.positions ?? []
  const returnPct = p?.return_percent ?? p?.return_pct
  const valuation = data?.valuation
  const valuationTime = valuation?.as_of == null ? null : new Date(valuation.as_of * 1000)
  const stats = [['Cash',money(market,p?.cash_balance)],['Holdings',money(market,p?.holdings_value ?? (data && positions.reduce((a,b)=>a+b.market_value,0)))],['Realized',money(market,p?.realized_pnl,true)],['Unrealized',money(market,p?.unrealized_pnl,true)],['Positions',data ? String(positions.length) : '—'],['Recorded trade count',p?.total_trades ?? '—']]
  return <div className="terminal-overview">
    <section className="portfolio-masthead"><div><p className="terminal-eyebrow">{market==='nse'?'NSE / INR · original benchmark':'Kraken spot / USD · operational paper portfolio'}</p><h1>{money(market,p?.total_equity)}</h1><span className="terminal-equity-label">Total equity</span> <b className={(p?.net_pnl ?? 0)<0?'loss-text':'profit-text'}>{money(market,p?.net_pnl,true)}{returnPct == null ? '' : ` (${returnPct>0?'+':''}${returnPct.toFixed(2)}%)`}</b></div>
    <button className="terminal-engine" onClick={inspect}><Activity size={16}/><span><small>Automation</small><strong>{engine}</strong></span><ArrowUpRight size={14}/></button></section>
    {error && <p role="status" className="terminal-note">Portfolio unavailable. {data ? 'Last received values shown.' : error}</p>}
    {valuation && <p className="terminal-note">
      {valuation.market_open === false ? 'Market closed · ' : ''}
      {valuation.source === 'valuation_journal' ? 'Last recorded portfolio valuation (not live)' :
        valuation.status === 'fresh' ? 'Fresh exchange marks' : valuation.status === 'market_closed' ? 'Last observed exchange marks (not live)' :
        valuation.status === 'cash_only' ? 'Cash only · no open positions' : 'Latest complete valuation unavailable · position marks may be stale'}
      {valuationTime && <> · <time dateTime={valuationTime.toISOString()}>{new Intl.DateTimeFormat('en-IN', {
        timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
      }).format(valuationTime)} IST</time></>}
      {valuation.source === 'valuation_journal' && ' · Individual marks below are not part of this snapshot.'}
    </p>}
    <dl className="portfolio-strip">{stats.map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    <PerformancePanel key={market} market={market}/>
    <div className="terminal-bottom"><section className="work-panel"><div className="work-panel-head"><h2>Open positions</h2><small>{positions.length}</small></div>{positions.length ? <div className="overflow-auto"><table className="data-table"><thead><tr><th>Instrument</th><th>Mark</th><th>Unrealized</th></tr></thead><tbody>{positions.map(p=><tr key={p.id}><td>{p.symbol}</td><td>{money(market,p.current_price)} {p.valuation_stale && <small className="terminal-note">last stored</small>}</td><td className={p.unrealized_pnl<0?'loss-text':'profit-text'}>{money(market,p.unrealized_pnl,true)}</td></tr>)}</tbody></table></div> : <p className="terminal-note">{data?'No open positions.':'Positions not available yet.'}</p>}</section>
    <section className="work-panel"><div className="work-panel-head"><h2>Recent executions</h2><small>Paper ledger</small></div>{fills.data?.trades.length ? <div className="overflow-auto"><table className="data-table"><thead><tr><th>Instrument</th><th>Side</th><th>Fill</th></tr></thead><tbody>{fills.data.trades.slice(0,5).map(t=><tr key={t.id}><td>{t.symbol}</td><td className={t.side==='buy'?'profit-text':'loss-text'}>{t.side.toUpperCase()}</td><td>{money(market,t.price ?? t.fill_price)}</td></tr>)}</tbody></table></div> : <p className="terminal-note">{fills.error?'Ledger unavailable.':!fills.data?'Loading ledger…':market==='crypto'?'No fills in the new ledger; legacy activity is aggregate-only.':'No recorded fills.'}</p>}</section></div>
  </div>
}
