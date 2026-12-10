'use client'

import { money, useTerminalData } from '@/lib/terminal'
import { equitySegments, swingNames, swingPhase, type SwingHome, type SwingId } from '@/lib/swing-home'

const time = (at: number) => `${new Date(at * 1000).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', hourCycle: 'h23' })} IST`

export default function SwingOverview({ id }: { id: SwingId }) {
  const { data, error } = useTerminalData<SwingHome>(`/swing-home?book=${id}`, 10000)
  const market = id === 'kraken-breakout' ? 'crypto' : 'nse'
  const fmt = (value?: number | null, signed = false) => money(market, value, signed)
  const equity = error && data?.positions.length ? null : data?.equity
  const net = data && equity != null ? equity - data.capital : null
  const points = data?.points ?? []
  const first = points[0]
  const last = points.at(-1)
  const high = Math.max(data?.capital ?? 0, ...points.map(p => p.equity))
  const low = Math.min(data?.capital ?? 0, ...points.map(p => p.equity))
  const x = (at: number) => 20 + (at - (first?.at ?? 0)) / Math.max(1, (last?.at ?? 0) - (first?.at ?? 0)) * 920
  const y = (value: number) => 185 - (high === low ? .5 : (value - low) / (high - low)) * 160
  const fresh = !error && data?.status && data.status.at >= data.asOf - 90
  return <div className="terminal-overview">
    <section className="portfolio-masthead"><div><p className="terminal-eyebrow">{market === 'nse' ? 'NSE · INR' : 'Kraken spot · USD'} · isolated paper experiment</p>
      <h1>{swingNames[id]}</h1><span className="terminal-equity-label">Net liquidation equity</span> <strong>{equity == null ? 'Unavailable' : fmt(equity)}</strong>
    </div><div className="terminal-engine"><span><small>Automation</small><strong>{error ? 'Feed unavailable' : data ? swingPhase(data) : 'Loading status'}</strong></span></div></section>
    {error && <p role="status" className="terminal-note">Swing feed unavailable. {data ? 'Last received ledger records shown.' : error}</p>}
    {fresh && <p className="terminal-note">{data.status!.quotes > 0 ? `Scanning quotes · ${data.status!.quotes} fresh quotes at heartbeat` : 'No fresh quotes at heartbeat'} · {time(data.status!.at)}{data.status!.error ? ` · ${data.status!.error.replaceAll('_', ' ')}` : ''}</p>}
    <p className="terminal-note">Home selection changes the display only. Plans record selected targets, not fills. Per-symbol rejection reasons are not recorded by these frozen workers.</p>
    <dl className="portfolio-strip">{[
      ['Cash', fmt(data?.cash)], ['Net P&L', fmt(net, true)], ['Net return', net == null ? '—' : `${(net / data!.capital * 100).toFixed(3)}%`],
      ['Realized', fmt(data?.realized, true)], ['Fees', fmt(data?.fees)], ['Fills / closes', data ? `${data.fillCount} / ${data.closes}` : '—'],
      ['Sampled drawdown', !error && data?.drawdown != null ? `${(data.drawdown * 100).toFixed(3)}%` : '—'],
    ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    <section className="work-panel performance-panel" aria-label="Swing equity history"><div className="work-panel-head"><h2>Equity history</h2><small>{last ? `${fmt(last.equity)} · ${time(last.at)}` : ''}</small></div>
      <div className="performance-plot">{!last ? <p className="terminal-note">No recorded equity checkpoints yet.</p> :
        <svg viewBox="0 0 960 200" role="img" aria-label={`${points.length} observed swing equity checkpoints`}>
          <line x1="20" x2="940" y1={y(data!.capital)} y2={y(data!.capital)} stroke="currentColor" strokeDasharray="4 5" opacity="0.35"/>
          {equitySegments(points).map(segment => segment.length === 1 ? <circle key={segment[0].at} cx={x(segment[0].at)} cy={y(segment[0].equity)} r="2" fill="currentColor"/> :
            <polyline key={segment[0].at} points={segment.map(p => `${x(p.at)},${y(p.equity)}`).join(' ')} fill="none" stroke="currentColor" strokeWidth="2"/>)}
        </svg>}
      </div><p className="terminal-note">Recorded liquidation marks only; gaps are not filled. Dashed line: starting virtual capital.</p>
    </section>
    <section className="work-panel"><div className="work-panel-head"><h2>Holdings</h2></div>{data?.positions.length ? <div className="overflow-auto"><table className="data-table"><thead><tr><th>Instrument</th><th>Quantity</th><th>Cost basis</th></tr></thead><tbody>{data.positions.map(p => <tr key={p.symbol}><td>{p.symbol}</td><td>{p.qty}</td><td>{fmt(p.basis)}</td></tr>)}</tbody></table></div> : <p className="terminal-note">{data ? 'No open holdings.' : 'Holdings unavailable.'}</p>}</section>
    <section className="work-panel"><div className="work-panel-head"><h2>Scheduled trade decisions</h2></div>{data?.plans.length ? <div className="overflow-auto"><table className="data-table"><thead><tr><th>Recorded</th><th>Signal date</th><th>Target holdings</th><th>Plan state</th></tr></thead><tbody>{data.plans.map(p => <tr key={p.due}><td>{time(p.created)}</td><td>{p.origin}</td><td>{p.target.length ? p.target.join(', ') : 'Cash target'}</td><td>{p.state.replaceAll('_', ' ')}</td></tr>)}</tbody></table></div> : <p className="terminal-note">{data ? 'No evaluation has recorded a plan.' : 'Decision history unavailable.'}</p>}</section>
    <section className="work-panel"><div className="work-panel-head"><h2>Paper execution history</h2><small>Latest 50 fills</small></div>{data?.fills.length ? <div className="overflow-auto"><table className="data-table"><thead><tr><th>Time</th><th>Instrument</th><th>Side</th><th>Quantity</th><th>Price</th><th>Fees</th><th>Net realized</th></tr></thead><tbody>{data.fills.map(f => <tr key={f.id}><td>{time(f.at)}</td><td>{f.symbol}</td><td>{f.side}</td><td>{f.quantity}</td><td>{fmt(f.price)}</td><td>{fmt(f.fee)}</td><td>{fmt(f.pnl, true)}</td></tr>)}</tbody></table></div> : <p className="terminal-note">{data ? 'No paper fills recorded.' : 'Execution history unavailable.'}</p>}</section>
  </div>
}
