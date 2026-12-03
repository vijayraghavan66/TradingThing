"use client"

interface Service { state: string; detail: string; last?: string | null; metrics?: Record<string,string | number | boolean | null> }
interface Status { uptime_seconds: number; components: Record<string,Service>; resources: { at:string; swap_mib:number; processes: Record<string,{cpu_pct?:number; rss_mib?:number}> }[] }

function ResourceTrend({ values, label }: { values: number[]; label: string }) {
  if (!values.length) return <span>Unavailable</span>
  const min=Math.min(...values), max=Math.max(...values)
  return <div className="flex items-center gap-3"><svg width="110" height="26" viewBox="0 0 110 26" role="img" aria-label={`${label}: ${values.length} samples, range ${min} to ${max}`}><polyline fill="none" stroke="var(--accent)" strokeWidth="1.5" points={values.map((v,i)=>`${3+i*104/Math.max(1,values.length-1)},${22-18*(v-min)/Math.max(.01,max-min)}`).join(' ')} /></svg><span className="tabular-nums">{values.at(-1)}</span></div>
}
import { useState } from 'react'
import { useTerminalData } from '@/lib/terminal'

export default function TerminalStatus() {
  const {data,error} = useTerminalData<Status>('/system/terminal-status',10000)
  const [active,setActive]=useState<string|null>(null)
  const component=active ? data?.components[active] : null
  return <div className="terminal-overview"><header className="portfolio-masthead"><div><p className="terminal-eyebrow">Runtime / local workstation</p><h1 className="terminal-title">System health</h1></div></header>
    {error && <p role="status" className="terminal-note">Status unavailable · {error}</p>}
    <div className="terminal-bottom"><section className="work-panel"><div className="work-panel-head"><h2>Components</h2></div>{!data && <p className="terminal-note">{error?'Waiting for the backend.':'Checking components…'}</p>}{Object.entries(data?.components??{}).map(([name,v])=><button key={name} className="terminal-status-row" aria-pressed={active===name} onClick={()=>setActive(name)}><span>{name}</span><strong>{v.state}</strong></button>)}</section>
    <section className="work-panel" aria-live="polite"><div className="work-panel-head"><h2>{active??'Component details'}</h2>{active && <button className="btn btn-sm" onClick={()=>setActive(null)}>Close</button>}</div>{component ? <><p>{component.detail}</p>{component.last && <p className="terminal-note">Last operation · {component.last}</p>}<dl className="terminal-detail">{Object.entries(component.metrics??{}).map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v == null?'Unavailable':String(v)}</dd></div>)}</dl></> : <p className="terminal-note">Select a component to inspect its reported state.</p>}</section></div>
    <section className="work-panel"><div className="work-panel-head"><h2>Resource Monitor</h2><small>15s samples · local processes</small></div>
    <div className="overflow-auto"><table className="data-table"><thead><tr><th>Process</th><th>CPU %</th><th>RSS MiB</th></tr></thead><tbody>{['Backend','Frontend','Ollama'].map(name=><tr key={name}><td>{name}</td>{(['cpu_pct','rss_mib'] as const).map(metric=><td key={metric}><ResourceTrend label={`${name} ${metric}`} values={(data?.resources??[]).flatMap(v=>{const n=v.processes[name]?.[metric];return n==null?[]:[n]})}/></td>)}</tr>)}</tbody></table></div>
    <p className="terminal-note">System swap used: {data?.resources.at(-1)?.swap_mib ?? '—'} MiB. Per-process RSS is not additive and excludes separately running model workers.</p></section></div>
}
