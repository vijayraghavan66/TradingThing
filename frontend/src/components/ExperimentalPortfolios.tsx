"use client"

import { useEffect, useState } from 'react'

const api = process.env.NEXT_PUBLIC_API_URL || '/api'
const profiles = ['scalping', 'intraday', 'swing']
const strategies = ['momentum', 'mean_reversion', 'breakout', 'ema_rsi']
type Experiment = { name: string; market: string; profile: string; strategy: string; enabled: boolean; accepted_events: number; cash: string; equity: string; net_pnl: string; fees: string; trades: number; stale_positions: string[]; decisions: {symbol: string; action: string; outcome: string; rationale: string; rejection: string | null}[] }

export default function ExperimentalPortfolios() {
  const [rows, setRows] = useState<Experiment[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [models, setModels] = useState<{name:string;status:string;note:string}[]>([])
  useEffect(() => {
    const ctl = new AbortController()
    const read = async (path: string) => {
      const r = await fetch(`${api}/intel/${path}`, {signal: ctl.signal})
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      return r.json()
    }
    const load = () => { if (!document.hidden) void read('shadow').then(rows => {setRows(rows); setError('')}).catch(e => {if (!ctl.signal.aborted) setError(String(e))}) }
    load()
    void read('models').then(data => setModels(data.models)).catch(e => {if (!ctl.signal.aborted) setError(String(e))})
    const timer = setInterval(load, 5000)
    return () => {ctl.abort(); clearInterval(timer)}
  }, [])
  async function update(row: Experiment, change: Partial<Experiment>) {
    setBusy(true); setError('')
    const {profile, strategy, enabled} = {...row, ...change}
    try {
      const r = await fetch(`${api}/intel/shadow/${encodeURIComponent(row.name)}/config`, {method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify({profile, strategy, enabled})})
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      const saved = await r.json()
      setRows(previous => previous.map(item => item.name === row.name ? {...item, ...saved} : item))
    } catch (e) { setError(String(e)) } finally { setBusy(false) }
  }
  return <section className="space-y-4" aria-label="Experimental portfolios">
    <h2 className="text-lg font-semibold">Live experimental portfolios</h2>
    <p>Isolated paper balances. Enabling entries here does not enable either operational trader.</p>
    {error && <p role="alert">Experimental service unavailable: {error}</p>}
    {models.map(m => <p key={m.name}>{m.name} · {m.status} — {m.note}</p>)}
    {rows.map(row => <article key={row.name} className="space-y-2 border-t py-3">
      <h3>{row.market === 'nse' ? 'NSE · INR' : 'Kraken spot · USD'}</h3>
      <p>Equity {Number(row.equity).toFixed(2)} · Cash {Number(row.cash).toFixed(2)} · Net P&amp;L {Number(row.net_pnl).toFixed(2)} · Fees {Number(row.fees).toFixed(2)}</p>
      <p>{row.accepted_events} accepted market events · {row.trades} closed trades {row.stale_positions.length ? `· Stale marks: ${row.stale_positions.join(', ')}` : ''}</p>
      <div className="flex flex-wrap gap-3">
        <label>Profile <select disabled={busy} value={row.profile} onChange={e => void update(row, {profile:e.target.value})}>{profiles.map(p => <option key={p}>{p}</option>)}</select></label>
        <label>Strategy <select disabled={busy} value={row.strategy} onChange={e => void update(row, {strategy:e.target.value})}>{strategies.map(s => <option key={s}>{s}</option>)}</select></label>
        <button type="button" className="btn btn-secondary" disabled={busy} onClick={() => void update(row, {enabled:!row.enabled})}>{row.enabled ? 'Pause experimental entries' : 'Enable experimental entries'}</button>
      </div>
      {row.decisions.slice(0, 12).map((d, i) => <p key={`${d.symbol}-${i}`}>{d.symbol} · {d.action} · {d.outcome} — {d.rejection || d.rationale}</p>)}
    </article>)}
  </section>
}
