"use client"

import { useState } from 'react'
import { Market, money, useTerminalData } from '@/lib/terminal'

const ranges = [['today','Today'],['24h','24H'],['7d','7D'],['30d','30D'],['90d','90D'],['all','All']] as const
const metrics = [['equity','Equity'],['net','Net P&L'],['return_pct','Return'],['drawdown','Drawdown'],['realized','Realized'],['unrealized','Unrealized']] as const
export interface Point { time: number; equity: number; net: number; realized: number; unrealized: number; return_pct: number | null; drawdown: number | null }
interface SessionStats { completed_sessions: number; observed_sessions: number; target: number; comparable_target: number; net: number | null; average: number | null }
interface ResearchTarget { daily_target: number; required_daily_return_pct: number | null; today_achievement_pct: number | null; today_at: number | null; from_date: string; calendar_complete: boolean; total: SessionStats; rolling_7d: SessionStats; rolling_30d: SessionStats }
export interface Performance { points: Point[]; daily_pnl: number | null; initial_capital: number | null; latest_at: number | null; research_target?: ResearchTarget | null }

export default function PerformancePanel({ market }: { market: Market }) {
  const [range, setRange] = useState<typeof ranges[number][0]>('7d')
  const [metric, setMetric] = useState<typeof metrics[number][0]>('equity')
  const [cursor, setCursor] = useState<number | null>(null)
  const { data, error } = useTerminalData<Performance>(`/performance/${market}?range=${range}`, 60000)
  const points = (data?.points ?? []).filter(p => p[metric] != null)
  const ref = metric === 'equity' ? data?.initial_capital ?? null : 0
  const values = points.map(p => p[metric]!)
  const high = Math.max(...values, ref ?? -Infinity)
  const low = Math.min(...values, ref ?? Infinity)
  const spread = Math.max(high - low, metric === 'return_pct' || metric === 'drawdown' ? .01 : .1)
  const start = points[0]?.time ?? 0
  const span = Math.max(1, (points.at(-1)?.time ?? start) - start)
  const x = (p: Point) => 24 + (p.time-start)/span*932
  const y = (v: number) => 204 - (v-low)/spread*176
  const index = Math.min(cursor ?? Math.max(0, points.length-1), points.length-1)
  const current = points[index]
  const label = (v: number) => metric === 'return_pct' || metric === 'drawdown' ? `${v.toFixed(2)}%` : money(market,v)
  return <section className="work-panel performance-panel" aria-label="Portfolio performance">
    <div className="work-panel-head"><div><p className="terminal-eyebrow">Portfolio journal</p><h2>Performance</h2></div>
      <div className="terminal-tabs" aria-label="Performance range">{ranges.map(([v, text]) => <button key={v} aria-pressed={range===v} onClick={() => {setRange(v);setCursor(null)}}>{text}</button>)}</div>
    </div>
    <div className="work-panel-head performance-options"><select aria-label="Performance metric" className="input-field" value={metric} onChange={e => {setMetric(e.target.value as typeof metric);setCursor(null)}}>{metrics.map(([v,t]) => <option value={v} key={v}>{t}</option>)}</select>
      <div className="text-right"><span className="terminal-eyebrow">Today&apos;s P&L</span><div className="tabular-nums">{money(market,data?.daily_pnl,true)}</div></div></div>
    {market === 'nse' && data?.research_target && <section aria-label="NSE research objective" className="performance-options">
      <p className="terminal-note"><strong>NSE research objective</strong> · {money(market,data.research_target.daily_target)} net per trading session{data.research_target.required_daily_return_pct == null ? '' : ` (${data.research_target.required_daily_return_pct.toFixed(2)}% of starting capital)`}. Reporting only; does not affect orders or risk limits.</p>
      <dl className="portfolio-strip">
        <div><dt>Today vs target</dt><dd>{data.research_target.today_achievement_pct == null ? '—' : `${data.research_target.today_achievement_pct.toFixed(1)}%`}</dd></div>
        <div><dt>7-day daily average</dt><dd>{money(market,data.research_target.rolling_7d.average,true)}</dd></div>
        <div><dt>30-day daily average</dt><dd>{money(market,data.research_target.rolling_30d.average,true)}</dd></div>
        <div><dt>Observed cumulative net</dt><dd>{money(market,data.research_target.total.net,true)}</dd></div>
        <div><dt>Total session target</dt><dd>{money(market,data.research_target.total.target)}</dd></div>
      </dl>
      <p className="terminal-note">{data.research_target.total.observed_sessions}/{data.research_target.total.completed_sessions} completed sessions have consecutive closing marks · comparable target {money(market,data.research_target.total.comparable_target)} · since {data.research_target.from_date}. {data.research_target.calendar_complete ? 'Missing marks are not counted as zero.' : 'Calendar incomplete; targets only count verified sessions.'}</p>
    </section>}
    {error && <p role="status" className="terminal-note">Performance feed unavailable. {data ? 'Showing the last response.' : error}</p>}
    <div className="performance-plot">
      {points.length === 0 ? <div className="terminal-empty"><strong>{!data && !error ? 'Loading valuation journal…' : 'No observed valuations in this range'}</strong><span>Snapshots are recorded every five minutes when holdings have valid fresh marks. Earlier values are not reconstructed.</span></div> : <>
        <div className="performance-readout"><strong>{label(current[metric]!)}</strong><span>{new Date(current.time*1000).toLocaleString(undefined,{timeZone:market==='nse'?'Asia/Kolkata':'UTC'})} {market==='nse'?'IST':'UTC'}</span></div>
        <svg viewBox="0 0 980 224" preserveAspectRatio="none" role="img" aria-label={`${metric} from ${points.length} observed valuations`} onPointerMove={e => {const box=e.currentTarget.getBoundingClientRect();const t=(e.clientX-box.left)/box.width*980;let best=0;for(let i=1;i<points.length;i++){if(Math.abs(x(points[i])-t)<Math.abs(x(points[best])-t))best=i}setCursor(best)}} onPointerLeave={() => setCursor(null)}>
          {[28,86,145,204].map(y => <line key={y} x1="24" x2="956" y1={y} y2={y} stroke="var(--border-1)" vectorEffect="non-scaling-stroke"/>)}
          {ref !== null && <line x1="24" x2="956" y1={y(ref)} y2={y(ref)} stroke="var(--text-3)" strokeDasharray="4 5" vectorEffect="non-scaling-stroke"/>}
          <polyline points={points.map(p=>`${x(p)},${y(p[metric]!)}`).join(' ')} fill="none" stroke={current.net<0?'var(--loss)':'var(--profit)'} strokeWidth="2" vectorEffect="non-scaling-stroke" />
          <line x1={x(current)} x2={x(current)} y1="20" y2="208" stroke="var(--text-3)" strokeDasharray="2 5" vectorEffect="non-scaling-stroke"/>
          <circle cx={x(current)} cy={y(current[metric]!)} r="4" fill="var(--text-1)" />
        </svg>
        {points.length>1 && <input type="range" min={0} max={points.length-1} value={index} aria-label="Inspect valuation timestamp" onChange={e=>setCursor(Number(e.target.value))}/>}
      </>}
    </div>
    {data && data.points.length > 0 && <button className="btn btn-sm btn-secondary" onClick={() => {
      const csv = ['utc_timestamp,equity,net_pnl,return_pct,realized,unrealized,drawdown_pct', ...data.points.map(p=>[new Date(p.time*1000).toISOString(),p.equity,p.net,p.return_pct,p.realized,p.unrealized,p.drawdown].join(','))].join('\n')
      const url=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'})); const a=document.createElement('a'); a.href=url;a.download=`${market}-${range}-valuations.csv`; a.click(); setTimeout(()=>URL.revokeObjectURL(url),1000)
    }}>Export displayed valuations</button>}
    <p className="terminal-note">Observed valuations only · up to 90 days retained · {metric === 'equity' ? 'dashed line: starting capital' : 'dashed line: zero'}.</p>
  </section>
}
