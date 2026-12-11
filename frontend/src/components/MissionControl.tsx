"use client"

import { useCallback, useEffect, useState } from "react"
import { Card } from "@/components/ui/card"

const API = process.env.NEXT_PUBLIC_API_URL || "/api"

type Row = Record<string, any>
const money = (v: any, c = "") => (v == null ? "—" : `${c === "USD" ? "$" : c === "INR" ? "₹" : ""}${Number(v).toLocaleString(undefined, { maximumFractionDigits: 2 })}`)
const pct = (v: any) => (v == null ? "—" : `${(v * 100).toFixed(2)}%`)
const ago = (s: any) => (s == null ? "—" : s < 90 ? `${Math.round(s)}s` : s < 5400 ? `${Math.round(s / 60)}m` : `${(s / 3600).toFixed(1)}h`)
const tone = (h: string) => ({ healthy: "text-emerald-500", degraded: "text-amber-500", unhealthy: "text-red-500", stopped: "text-zinc-500" } as Row)[h] || ""

function Stat({ label, value, warn }: { label: string; value: any; warn?: boolean }) {
  return (
    <div className="rounded-md border border-border p-3" data-testid={`count-${label}`}>
      <div className="text-[11px] uppercase tracking-wide text-muted-foreground">{label}</div>
      <div className={`text-2xl font-semibold tabular-nums ${warn ? "text-red-500" : ""}`}>{value ?? "—"}</div>
    </div>
  )
}

function Spark({ points }: { points: { at: number; equity: number }[] }) {
  if (points.length < 2) return <div className="text-xs text-muted-foreground">Not enough equity history yet</div>
  const ys = points.map(p => p.equity), lo = Math.min(...ys), hi = Math.max(...ys), span = hi - lo || 1
  const d = points.map((p, i) => `${(i / (points.length - 1)) * 600},${120 - ((p.equity - lo) / span) * 110}`).join(" ")
  return <svg viewBox="0 0 600 125" className="h-32 w-full"><polyline fill="none" stroke="currentColor" strokeWidth="1.5" points={d} /></svg>
}

export default function MissionControl() {
  const [data, setData] = useState<Row | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [selected, setSelected] = useState<string>("")
  const [detail, setDetail] = useState<Row | null>(null)

  const load = useCallback(async () => {
    try {
      const r = await fetch(`${API}/system/mission-control`)
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      setData(await r.json()); setError(null)
    } catch (e: any) { setError(String(e.message || e)) }
  }, [])
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t) }, [load])

  const micro = selected.startsWith("Kraken microstructure / ") ? selected.split(" / ")[1] : null
  useEffect(() => {
    if (!micro) { setDetail(null); return }
    let live = true
    const f = () => fetch(`${API}/system/mission-control/strategy/${encodeURIComponent(micro)}`).then(r => r.ok ? r.json() : null).then(d => live && setDetail(d)).catch(() => {})
    f(); const t = setInterval(f, 5000); return () => { live = false; clearInterval(t) }
  }, [micro])

  const togglePause = async (book: string, paused: boolean) => {
    await fetch(`${API}/system/mission-control/pause`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ book, paused }) })
    load()
  }

  if (!data) return <Card className="p-6">{error ? `Mission Control unavailable: ${error}` : "Loading runtime telemetry…"}</Card>
  const c = data.counts, books: Row[] = [data.benchmark, ...data.books]
  const book = books.find(b => b.name === selected) || data.benchmark
  const microStatus = data.workers.find((w: Row) => w.service === "kraken-microstructure")
  const paused: string[] = microStatus?.paused || []
  const leaderboard = [...data.books].filter(b => b.fills).sort((a, b) => (b.return_net ?? 0) - (a.return_net ?? 0))
  const events: Row[] = data.workers.flatMap((w: Row) => (w.recent_events || []).map((e: Row) => ({ ...e, worker: w.label }))).sort((a: Row, b: Row) => b.at - a.at).slice(0, 40)

  return (
    <div className="space-y-4" data-testid="mission-control">
      <div className="flex items-baseline justify-between">
        <h1 className="text-xl font-semibold">Mission Control</h1>
        <span className="text-xs text-muted-foreground">Live telemetry · updated {new Date(data.at * 1000).toLocaleTimeString()} {error && `· last refresh failed: ${error}`}</span>
      </div>

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8">
        <Stat label="Strategy workers" value={c.configured_strategies} />
        <Stat label="Running" value={c.running_workers} />
        <Stat label="Healthy" value={c.healthy} />
        <Stat label="Degraded" value={c.degraded} warn={c.degraded > 0} />
        <Stat label="Unhealthy" value={c.unhealthy} warn={c.unhealthy > 0} />
        <Stat label="Stopped" value={c.stopped} />
        <Stat label="Scanning" value={c.scanning} />
        <Stat label="Evaluating" value={c.evaluating} />
        <Stat label="Waiting" value={c.waiting} />
        <Stat label="Managing positions" value={c.managing} />
        <Stat label="Idle (no input)" value={c.idle} />
        <Stat label="Pending paper orders" value={c.pending_orders} />
        <Stat label="Training jobs" value={c.training_jobs} />
        <Stat label="Open positions" value={c.open_positions} />
        <Stat label="Recorded exits" value={c.completed_trades} />
        <Stat label="Worker errors" value={c.worker_errors} warn={c.worker_errors > 0} />
        <Stat label="Portfolios" value={c.portfolios} />
        <Stat label="Profitable" value={c.profitable_portfolios} />
        <Stat label="Losing" value={c.losing_portfolios} />
        <Stat label="Untraded" value={c.untraded_portfolios} />
        <Stat label="Feeds w/ fresh quotes" value={c.workers_with_fresh_quotes} />
        <Stat label="Unmarked portfolios" value={c.unmarked_portfolios} />
        <Stat label="CPU" value={`${data.system.cpu_pct}%`} />
        <Stat label="RAM" value={`${data.system.ram_pct}%`} />
        <Stat label="Load (1m)" value={data.system.load[0].toFixed(2)} />
      </div>
      <Card className="space-y-3 p-4" data-testid="runtime-recovery">
        <h2 className="font-medium">Uptime, sleep and recovery</h2>
        {data.runtime?.error ? <p className="text-sm text-red-500">{data.runtime.error}</p> : data.runtime && (
          <>
            <div className="flex flex-wrap gap-4 text-sm">
              <span>System uptime: {ago(data.runtime.uptime_s)}</span>
              <span>PaperTrade sleep guard: {data.runtime.stale ? "STALE" : data.runtime.assertion?.active ? "active" : "inactive"}</span>
              <span>Display sleep: {data.runtime.assertion?.display_sleep_allowed ? "allowed" : "unknown"}</span>
              <span>Missed swing evaluations: {data.runtime.missed_evaluations}</span>
              <span>Power history: {data.runtime.power_history}</span>
            </div>
            <p className="text-xs text-muted-foreground">{data.runtime.assertion?.limitation}</p>
            {(data.runtime.errors || []).map((e: string, i: number) => <p key={i} className="text-xs text-red-500">{e}</p>)}
            <table className="w-full text-xs" data-testid="feed-availability">
              <thead><tr className="text-left"><th>Feed</th><th>Now</th><th>Observed up</th><th>Observed down</th><th>Unknown gaps</th></tr></thead>
              <tbody>{(data.runtime.feeds || []).map((f: Row) => <tr key={f.service}>
                <td>{f.service}</td><td>{!f.expected ? "session closed" : f.available ? "available" : "unavailable"}</td>
                <td>{ago(f.up_s)}</td><td>{ago(f.down_s)}</td><td>{ago(f.unknown_s)}</td>
              </tr>)}</tbody>
            </table>
            <p className="text-xs text-muted-foreground">Availability is observed since monitor installation, not reconstructed history. Missing monitor intervals are unknown, never counted as uptime. Recovery never replays expired entries or bypasses quote, depth or session gates.</p>
            <div className="max-h-64 overflow-auto">
              <table className="w-full text-xs" data-testid="sleep-history">
                <thead><tr className="text-left"><th>Time</th><th>Event</th><th>Worker</th><th>Details</th></tr></thead>
                <tbody>{(data.runtime.history || []).map((e: Row, i: number) => <tr key={i}>
                  <td>{new Date(e.at * 1000).toLocaleString()}</td><td>{e.kind}</td><td>{e.service}</td>
                  <td>{JSON.stringify(e.detail)}</td>
                </tr>)}</tbody>
              </table>
            </div>
          </>
        )}
      </Card>
      <Card className="space-y-3 p-4" data-testid="forward-comparisons">
        <h2 className="font-medium">NSE forward performance vs actual passive controls</h2>
        <p className="text-xs text-muted-foreground">Historical net-liquidation estimates, not realized profits. Matched recorded session-minutes include paid entry costs and estimated exit costs. Minute buckets are not exact simultaneous quotes. No missing marks are carried forward; one session is not evidence of durable outperformance.</p>
        {(data.swing_comparisons || []).map((s: Row) => <div key={s.service} className="space-y-2 border-t pt-2" data-testid={`comparison-${s.service}`}>
          <h3 className="text-sm font-medium">{s.service}</h3>
          {s.error ? <p className="text-xs text-red-500">{s.error}</p> : <>
            <p className="text-xs">{s.latest ? `Last common mark: ${new Date(s.latest.at * 1000).toLocaleString()} · ${s.matched_minutes} matched minutes` : "No common recorded mark available"}</p>
            <table className="w-full text-xs"><thead><tr className="text-left"><th>Book</th><th>Historical NLV</th><th>NLV return</th><th>Realized P&amp;L (ledger)</th><th>Unrealized liquidation P&amp;L</th><th>Fees paid</th><th>Recorded fills / exits</th></tr></thead>
              <tbody>{["strategy", "passive"].map(k => <tr key={k}>
                <td>{k}</td><td>{money(s.latest?.[`${k}_nlv`], "INR")}</td><td>{pct(s.latest?.[`${k}_return`])}</td>
                <td>{money(s.books[k].realized, "INR")}</td><td>{money(s.books[k].unrealized_liquidation_pnl, "INR")}</td>
                <td>{money(s.books[k].fees_paid, "INR")}</td><td>{s.books[k].fills} / {s.books[k].closes}</td>
              </tr>)}</tbody>
            </table>
            <p className="text-xs">Estimated excess return: {s.latest ? `${(s.latest.excess_return * 100).toFixed(3)} percentage points` : "unavailable"} · Passive coverage: {s.passive_coverage.held_symbols}/{s.passive_coverage.target_symbols} symbols; cash {money(s.passive_coverage.cash, "INR")}.</p>
            <p className="text-xs text-muted-foreground">{s.benchmark} Realized P&amp;L/fees reflect the current ledger; the unrealized component is unavailable if fills occurred since the historical mark bucket.</p>
            <details className="text-xs"><summary>Matched daily observations and unfilled passive allocations</summary>
              <p>{s.passive_coverage.unfilled_symbols.join(", ") || "No unfilled allocations"}</p>
              <table className="w-full"><thead><tr className="text-left"><th>Session</th><th>Strategy NLV</th><th>Passive NLV</th><th>Excess (pp)</th></tr></thead>
                <tbody>{s.history.map((h: Row) => <tr key={h.session}><td>{h.session}</td><td>{money(h.strategy_nlv, "INR")}</td><td>{money(h.passive_nlv, "INR")}</td><td>{(h.excess_return * 100).toFixed(3)}</td></tr>)}</tbody>
              </table>
            </details>
          </>}
        </div>)}
      </Card>
      {data.schedule && !data.schedule.error && (
        <Card className="p-4" data-testid="swing-schedule">
          <h2 className="mb-2 font-medium">Next scheduled frozen swing evaluations</h2>
          <table className="w-full text-xs"><thead><tr className="text-left text-muted-foreground"><th>Worker</th><th>Next evaluation (local)</th><th>In</th><th>Window</th><th>Following</th><th>Cadence</th></tr></thead>
            <tbody>{Object.entries(data.schedule).map(([svc, s]: [string, any]) => (
              <tr key={svc} data-testid={`schedule-${svc}`}>
                <td>{svc}</td>
                <td>{s.next ? new Date(s.next * 1000).toLocaleString() : (s.reason || "—")}</td>
                <td>{s.in_window ? "in window now" : s.next ? ago(s.next - data.at) : "—"}</td>
                <td>{s.window_s ? `${s.window_s / 60} min` : "—"}</td>
                <td>{s.following ? new Date(s.following * 1000).toLocaleDateString() : "—"}</td>
                <td>every {s.cadence_sessions} sessions ({s.market})</td>
              </tr>))}</tbody></table>
        </Card>
      )}
      <p className="text-xs text-muted-foreground">{data.note} A running process counts as healthy only with fresh, error-free telemetry; it counts as trading only when it has market input, evaluations, orders or positions.</p>

      <Card className="p-4">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <label className="text-sm font-medium" htmlFor="pf">Portfolio</label>
          <select id="pf" data-testid="portfolio-select" className="rounded border border-border bg-background px-2 py-1 text-sm" value={book.name} onChange={e => setSelected(e.target.value)}>
            {books.map(b => <option key={b.name} value={b.name}>{b.benchmark ? "★ " : ""}{b.name}{b.frozen && !b.benchmark ? " (frozen)" : ""}</option>)}
          </select>
          {micro && microStatus && (
            <button data-testid="pause-toggle" className="rounded border border-border px-2 py-1 text-xs" onClick={() => togglePause(micro, !paused.includes(micro))}>
              {paused.includes(micro) ? "Resume entries" : "Pause entries"}
            </button>
          )}
        </div>
        {book.note && <p className="mt-2 text-xs text-muted-foreground">{book.note} Legacy counter: {book.legacy_trade_count}; recorded fills: {book.fills}.</p>}
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8 text-sm">
          <div>Equity<div className="font-semibold">{money(book.equity, book.currency)}</div></div>
          <div>Initial<div className="font-semibold">{money(book.initial, book.currency)}</div></div>
          <div>Return (net)<div className="font-semibold">{pct(book.return_net)}</div></div>
          <div>Realized<div className="font-semibold">{money(book.realized, book.currency)}</div></div>
          <div>Unrealized<div className="font-semibold">{money(book.unrealized ?? (book.equity != null && book.cash != null && book.realized != null && book.initial != null ? book.equity - book.initial - book.realized : null), book.currency)}</div></div>
          <div>Fees<div className="font-semibold">{money(book.fees, book.currency)}</div></div>
          <div>Positions<div className="font-semibold">{book.positions}</div></div>
          <div>Fills<div className="font-semibold">{book.fills ?? "—"}</div></div>
        </div>
        {detail && (
          <div className="mt-4 space-y-3">
            <Spark points={detail.equity} />
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8 text-sm">
              <div>Daily<div className="font-semibold">{money(detail.summary.daily, "USD")}</div></div>
              <div>Weekly<div className="font-semibold">{money(detail.summary.weekly, "USD")}</div></div>
              <div>Overall<div className="font-semibold">{money(detail.summary.overall, "USD")}</div></div>
              <div>Fees<div className="font-semibold">{money(detail.summary.fees, "USD")}</div></div>
              <div>Slippage<div className="font-semibold">{money(detail.summary.slippage, "USD")}</div></div>
              <div>Wins / losses<div className="font-semibold">{detail.summary.wins} / {detail.summary.losses}</div></div>
              <div>Profit factor<div className="font-semibold">{detail.summary.profit_factor?.toFixed(2) ?? "—"}</div></div>
              <div>Avg hold<div className="font-semibold">{ago(detail.summary.avg_hold_s)}</div></div>
            </div>
            <table className="w-full text-xs"><thead><tr className="text-left text-muted-foreground"><th>Time</th><th>Side</th><th>Symbol</th><th>Qty</th><th>Price</th><th>Liq.</th><th>Fee</th><th>Slip.</th><th>P&L</th><th>Hold</th><th>Reason</th></tr></thead>
              <tbody>{detail.fills.slice(0, 30).map((f: Row, i: number) => <tr key={i}><td>{new Date(f.at * 1000).toLocaleTimeString()}</td><td>{f.side}</td><td>{f.symbol}</td><td>{f.qty}</td><td>{f.price}</td><td>{f.liquidity}</td><td>{money(f.fee / 1e6)}</td><td>{money(f.slippage / 1e6)}</td><td>{f.pnl == null ? "" : money(f.pnl / 1e6)}</td><td>{f.hold_s ? ago(f.hold_s) : ""}</td><td>{f.reason}</td></tr>)}</tbody></table>
            <div className="text-xs"><span className="font-medium">Rejected opportunities: </span>{detail.rejections.map((r: Row) => `${r.reason} ×${r.n}`).join(" · ") || "none"}</div>
          </div>
        )}
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card className="p-4">
          <h2 className="mb-2 font-medium">Workers</h2>
          <table className="w-full text-xs"><thead><tr className="text-left text-muted-foreground"><th>Worker</th><th>Health</th><th>Phase</th><th>Telemetry age</th><th>Quotes</th><th>CPU</th><th>RSS</th><th>Error</th></tr></thead>
            <tbody>{data.workers.map((w: Row) => <tr key={w.service} data-testid={`worker-${w.service}`}><td>{w.label}{w.frozen ? " ❄" : ""}</td><td className={tone(w.health)}>{w.health}</td><td>{w.phase}</td><td>{ago(w.age_s)}</td><td>{w.fresh_quotes ?? "—"}</td><td>{w.resources?.cpu_pct ?? "—"}</td><td>{w.resources ? `${w.resources.rss_mib}M` : "—"}</td><td className="max-w-[16rem] truncate text-red-500">{w.errors.join("; ")}</td></tr>)}</tbody></table>
        </Card>
        <Card className="p-4">
          <h2 className="mb-2 font-medium">Leaderboard (traded books, net of fees)</h2>
          <table className="w-full text-xs"><thead><tr className="text-left text-muted-foreground"><th>#</th><th>Book</th><th>Return</th><th>Realized</th><th>Fees</th><th>Fills</th></tr></thead>
            <tbody>{leaderboard.map((b, i) => <tr key={b.name} className="cursor-pointer" onClick={() => setSelected(b.name)}><td>{i + 1}</td><td>{b.name}</td><td className={(b.return_net ?? 0) >= 0 ? "text-emerald-500" : "text-red-500"}>{pct(b.return_net)}</td><td>{money(b.realized, b.currency)}</td><td>{money(b.fees, b.currency)}</td><td>{b.fills}</td></tr>)}</tbody></table>
          {!leaderboard.length && <div className="text-xs text-muted-foreground">No book has traded yet.</div>}
        </Card>
      </div>

      <Card className="p-4">
        <h2 className="mb-2 font-medium">Live decisions and execution</h2>
        <table className="w-full text-xs"><thead><tr className="text-left text-muted-foreground"><th>Time</th><th>Worker</th><th>Model</th><th>Action</th><th>Symbol</th><th>Reason</th></tr></thead>
          <tbody>{events.map((e, i) => <tr key={i}><td>{new Date(e.at * 1000).toLocaleTimeString()}</td><td>{e.worker}</td><td>{e.model}</td><td>{e.action}</td><td>{e.symbol}</td><td>{e.reason}</td></tr>)}</tbody></table>
      </Card>

      {microStatus?.learning && (
        <Card className="p-4" data-testid="learning-progress">
          <h2 className="mb-2 font-medium">Learning progress (non-overlapping, settled, chronological labels)</h2>
          <table className="w-full text-xs"><thead><tr className="text-left text-muted-foreground"><th>Book</th><th>Best state obs / required</th><th>Total labels</th><th>States ready</th><th>OOS accuracy (n)</th><th>Expected net</th><th>Pre-cost edge (t, n)</th><th>Eligible</th><th>Top rejections</th></tr></thead>
            <tbody>{Object.entries(microStatus.learning).map(([name, l]: [string, any]) => (
              <tr key={name} data-testid={`learning-${name}`} className="cursor-pointer" onClick={() => setSelected(`Kraken microstructure / ${name}`)}>
                <td>{name}</td>
                <td>{l.best_current?.observations ?? 0} / {l.required}</td>
                <td>{l.observations_total}</td>
                <td>{l.states_ready} / {l.states}</td>
                <td>{l.accuracy == null ? "—" : pct(l.accuracy)} ({l.scored})</td>
                <td>{l.best_current?.expected_net == null ? "—" : pct(l.best_current.expected_net)}</td>
                <td>{l.gross?.mean == null ? "—" : `${(l.gross.mean * 1e4).toFixed(2)} bp (t=${l.gross.t?.toFixed(1) ?? "—"}, ${l.gross.n})`}</td>
                <td className={l.entry_eligible ? "text-emerald-500" : "text-muted-foreground"}>{l.entry_eligible ? "yes" : "no"}</td>
                <td>{(l.rejections || []).slice(0, 2).map((r: Row) => `${r.reason} ×${r.n}`).join(" · ") || "—"}</td>
              </tr>))}</tbody></table>
          <p className="mt-1 text-xs text-muted-foreground">Expected net = mean settled forward mid return for the current state minus maker+taker fees, spread and buffer. Entries require ≥ required observations and positive expected net.</p>
        </Card>
      )}

      <Card className="p-4">
        <h2 className="mb-2 font-medium">Latency (p50 / p95)</h2>
        <div className="grid gap-1 text-xs sm:grid-cols-2">{data.workers.flatMap((w: Row) => Object.entries(w.latency || {}).map(([k, v]: [string, any]) => <div key={w.service + k}>{w.label} · {k}: {v.p50?.toFixed(3)} / {v.p95?.toFixed(3)} (n={v.n})</div>))}</div>
      </Card>
    </div>
  )
}
