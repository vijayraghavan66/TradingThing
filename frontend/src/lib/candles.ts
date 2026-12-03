// Pure timestamp + candle aggregation helpers (no React, unit-tested).
export const IST_OFFSET_S = 19800 // Asia/Kolkata, no DST
const SESSION_OPEN_S = 9 * 3600 + 15 * 60

/** Normalise unix s / unix ms / numeric string / ISO string to unix seconds (float ok). Returns null if invalid. */
export function normalizeTime(ts: unknown): number | null {
  if (ts === null || ts === undefined || ts === '') return null
  let n: number
  if (typeof ts === 'number') n = ts
  else if (typeof ts === 'string' && /^\d+(\.\d+)?$/.test(ts.trim())) n = Number(ts)
  else {
    const ms = new Date(ts as string).getTime()
    if (isNaN(ms)) return null
    return ms / 1000
  }
  if (!isFinite(n) || n <= 0) return null
  return n > 1e11 ? n / 1000 : n // >1e11 => milliseconds
}

export function intervalSeconds(interval: string): number | null {
  if (interval === '1d') return 86400
  if (interval === '1wk') return 604800
  const m = /^(\d+)(m|h)$/.exec(interval)
  if (!m) return null
  return parseInt(m[1], 10) * (m[2] === 'm' ? 60 : 3600)
}

/** Start (unix s) of the candle containing tsSec. NSE aligns to IST day / 09:15 session; crypto to UTC. */
export function bucketStart(tsSec: number, interval: string, isCrypto: boolean): number {
  const iv = intervalSeconds(interval)
  if (iv === null) return Math.floor(tsSec)
  const off = isCrypto ? 0 : IST_OFFSET_S
  const localDay = Math.floor((tsSec + off) / 86400) * 86400 - off
  if (interval === '1d') return localDay
  if (interval === '1wk') {
    // Monday-based week (1970-01-01 was Thursday => Monday = day 4 mod 7)
    const dayIdx = Math.floor((tsSec + off) / 86400)
    const sinceMon = (dayIdx + 3) % 7
    return localDay - sinceMon * 86400
  }
  const origin = isCrypto ? localDay : localDay + SESSION_OPEN_S
  if (tsSec < origin) return origin - Math.ceil((origin - tsSec) / iv) * iv
  return origin + Math.floor((tsSec - origin) / iv) * iv
}

export interface Candle { time: number; open: number; high: number; low: number; close: number }

/**
 * Apply one genuine price event to the series' last candle. Returns the candle to
 * pass to series.update(), or null if the event must be ignored (invalid / older than last candle).
 * Never invents OHLC: a new candle opens at the first observed event price.
 */
export function applyTick(last: Candle | null, price: number, tsSec: number, interval: string, isCrypto: boolean): Candle | null {
  if (!isFinite(price) || price <= 0 || !isFinite(tsSec)) return null
  const t = bucketStart(tsSec, interval, isCrypto)
  if (last && t < last.time) return null // out-of-order / stale bucket
  if (last && t === last.time) {
    return { time: t, open: last.open, high: Math.max(last.high, price), low: Math.min(last.low, price), close: price }
  }
  return { time: t, open: price, high: price, low: price, close: price }
}
