import { normalizeTime, bucketStart, applyTick, IST_OFFSET_S } from '@/lib/candles'

const utc = (s: string) => Date.parse(s) / 1000

describe('normalizeTime', () => {
  const ref = utc('2026-12-03T10:00:00Z')
  test.each([[ref], [ref * 1000], [String(ref * 1000)], ['2026-12-03T10:00:00Z'], ['2026-12-03T10:00:00.000+00:00']])('%p', (v) => {
    expect(normalizeTime(v)).toBe(ref)
  })
  test('invalid', () => { expect(normalizeTime('abc')).toBeNull(); expect(normalizeTime(null)).toBeNull(); expect(normalizeTime(0)).toBeNull() })
  test('keeps sub-second precision', () => { expect(normalizeTime(ref * 1000 + 250)).toBeCloseTo(ref + 0.25, 3) })
})

describe('bucketStart', () => {
  test('NSE 1D aligns to IST midnight (matches Upstox daily candle)', () => {
    expect(bucketStart(utc('2026-12-03T04:00:00Z'), '1d', false)).toBe(utc('2026-12-02T18:30:00Z'))
  })
  test('NSE 5m aligns to 09:15 IST', () => {
    expect(bucketStart(utc('2026-12-03T03:49:59Z'), '5m', false)).toBe(utc('2026-12-03T03:45:00Z')) // 09:19:59 IST -> 09:15
    expect(bucketStart(utc('2026-12-03T03:50:00Z'), '5m', false)).toBe(utc('2026-12-03T03:50:00Z'))
  })
  test('NSE 1h aligns to :15', () => {
    expect(bucketStart(utc('2026-12-03T05:00:00Z'), '1h', false)).toBe(utc('2026-12-03T04:45:00Z')) // 10:30 IST -> 10:15
  })
  test('crypto 15m/1h/1d align to UTC', () => {
    expect(bucketStart(utc('2026-12-03T10:29:59Z'), '15m', true)).toBe(utc('2026-12-03T10:15:00Z'))
    expect(bucketStart(utc('2026-12-03T10:29:59Z'), '1h', true)).toBe(utc('2026-12-03T10:00:00Z'))
    expect(bucketStart(utc('2026-12-03T23:59:59Z'), '1d', true)).toBe(utc('2026-12-03T00:00:00Z'))
  })
  test('weekly starts Monday', () => {
    expect(bucketStart(utc('2026-12-03T10:00:00Z'), '1wk', true)).toBe(utc('2026-11-30T00:00:00Z'))
    expect(bucketStart(utc('2026-12-06T23:00:00Z'), '1wk', true)).toBe(utc('2026-11-30T00:00:00Z'))
    expect(bucketStart(utc('2026-12-07T00:00:00Z'), '1wk', true)).toBe(utc('2026-12-07T00:00:00Z'))
  })
  test('IST offset constant', () => { expect(IST_OFFSET_S).toBe(5.5 * 3600) })
})

describe('applyTick', () => {
  const t0 = utc('2026-12-03T10:00:00Z')
  const last = { time: t0, open: 100, high: 105, low: 99, close: 102 }
  test('same bucket updates H/L/C keeping open', () => {
    expect(applyTick(last, 106, t0 + 30, '1m', true)).toEqual({ time: t0, open: 100, high: 106, low: 99, close: 106 })
    expect(applyTick(last, 98, t0 + 30, '1m', true)).toEqual({ time: t0, open: 100, high: 105, low: 98, close: 98 })
  })
  test('boundary crossing opens a new candle at the event price (not previous close)', () => {
    expect(applyTick(last, 103, t0 + 60, '1m', true)).toEqual({ time: t0 + 60, open: 103, high: 103, low: 103, close: 103 })
  })
  test('out-of-order and invalid events are rejected', () => {
    expect(applyTick(last, 101, t0 - 60, '1m', true)).toBeNull()
    expect(applyTick(last, NaN, t0, '1m', true)).toBeNull()
    expect(applyTick(last, -1, t0, '1m', true)).toBeNull()
  })
  test('intraday event never lands in a daily candle of another day', () => {
    const day = { time: utc('2026-12-02T00:00:00Z'), open: 1, high: 2, low: 1, close: 2 }
    expect(applyTick(day, 5, utc('2026-12-03T10:00:00Z'), '1d', true)!.time).toBe(utc('2026-12-03T00:00:00Z'))
  })
  test('no prior candle creates first candle', () => { expect(applyTick(null, 7, t0, '1m', true)!.open).toBe(7) })
})
