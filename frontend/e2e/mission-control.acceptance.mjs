// Browser acceptance for Mission Control against the RUNNING deployment (read-only except a
// pause→resume round trip on one microstructure experiment, which is restored at the end).
// Usage: node e2e/mission-control.acceptance.mjs [http://127.0.0.1:3000] [--read-only]
import { createRequire } from 'node:module'
import { execSync } from 'node:child_process'
const require = createRequire(import.meta.url)
let pw
try { pw = require('playwright') } catch { pw = require(execSync('npm root -g').toString().trim() + '/playwright') }

const base = process.argv[2] || 'http://127.0.0.1:3000'
const readOnly = process.argv.includes('--read-only')
const results = []
const check = (name, ok, info = '') => { results.push({ name, ok, info }); console.log(`${ok ? 'PASS' : 'FAIL'} ${name} ${info}`) }

const browser = await pw.chromium.launch()
const page = await browser.newPage()
const errors = []
page.on('pageerror', e => errors.push(String(e)))
try {
  await page.goto(base, { waitUntil: 'networkidle' })
  await page.getByTestId('mission-control').waitFor({ timeout: 20000 })
  check('mission control renders as default screen', true)

  const api = await (await page.request.get(`${base}/api/system/mission-control`)).json()
  const c = api.counts
  await page.getByTestId('runtime-recovery').waitFor()
  check('sleep guard live and display sleep allowed', !api.runtime.stale && api.runtime.assertion.active && api.runtime.assertion.display_sleep_allowed)
  check('persistent sleep/wake history visible', await page.getByTestId('sleep-history').count() === 1 && api.runtime.history.some(e => e.kind === 'system_sleep'))
  check('feed availability includes unknown time', await page.getByTestId('feed-availability').count() === 1 && api.runtime.feeds.every(f => f.unknown_s >= 0))
  for (const [label, key] of [['Running', 'running_workers'], ['Healthy', 'healthy'], ['Portfolios', 'portfolios'], ['Open positions', 'open_positions'], ['Recorded exits', 'completed_trades']]) {
    const shown = (await page.getByTestId(`count-${label}`).innerText()).split('\n').pop().trim()
    // counts can legitimately move between polls; require agreement with a fresh API read
    const again = (await (await page.request.get(`${base}/api/system/mission-control`)).json()).counts[key]
    check(`runtime count "${label}" matches telemetry`, shown === String(c[key]) || shown === String(again), `ui=${shown} api=${c[key]}/${again}`)
  }

  const select = page.getByTestId('portfolio-select')
  const options = await select.locator('option').allInnerTexts()
  check('every book selectable (books + benchmark)', options.length === api.books.length + 1, `${options.length} options`)
  check('benchmark present', options.some(o => o.includes('benchmark')))
  check('operational crypto book present', options.some(o => o.includes('Operational Kraken / USD')))
  await page.getByTestId('forward-comparisons').waitFor()
  for (const comparison of api.swing_comparisons) {
    const row = page.getByTestId(`comparison-${comparison.service}`)
    check(`matched forward comparison ${comparison.service}`, await row.count() === 1 && !comparison.error && comparison.latest &&
      await row.getByText('Historical NLV', { exact: true }).count() === 1 &&
      await row.getByText('Realized P&L (ledger)', { exact: true }).count() === 1)
  }

  for (const name of [api.books.find(b => b.name.startsWith('Swing'))?.name, api.books.find(b => b.name.startsWith('NSE intraday'))?.name].filter(Boolean)) {
    await select.selectOption(name)
    await page.waitForTimeout(300)
    check(`switch to ${name}`, (await select.inputValue()) === name)
  }

  const micro = 'Kraken microstructure / scalp-5s'
  await select.selectOption(micro)
  await page.locator('svg polyline').or(page.getByText('Not enough equity history yet')).first().waitFor({ state: 'attached', timeout: 15000 })
  check('individual equity chart rendered', await page.locator('svg polyline').count() > 0)
  check('trade history table present', await page.locator('th', { hasText: 'Reason' }).count() > 0)
  check('rejection explanations present', await page.getByText('Rejected opportunities:').count() > 0)
  check('learning progress panel', await page.getByTestId('learning-scalp-5s').count() === 1)
  check('low-turnover books in learning panel', await page.getByTestId('learning-swing-momentum-1h').count() === 1)
  check('pre-cost edge column', await page.getByText('Pre-cost edge (t, n)').count() === 1)
  for (const svc of ['swing-nse', 'swing-kraken', 'swing-nse-sector-v1']) {
    const row = page.getByTestId(`schedule-${svc}`)
    const schedule = api.schedule[svc]
    const shown = await row.locator('td').nth(1).innerText()
    check(`next evaluation or explicit unavailability shown for ${svc}`,
      (await row.count()) === 1 && (schedule.next ? /\d/.test(shown) : !!schedule.reason && shown === schedule.reason), shown)
  }

  if (!readOnly) {
  const toggle = page.getByTestId('pause-toggle')
  const before = (await toggle.innerText()).trim()
  await toggle.click()
  await page.waitForFunction(b => document.querySelector('[data-testid=pause-toggle]')?.textContent?.trim() !== b, before, { timeout: 15000 })
  const ctl1 = (await (await page.request.get(`${base}/api/system/mission-control`)).json()).workers.find(w => w.service === 'kraken-microstructure')
  check('pause/resume reaches worker', before === 'Pause entries' ? ctl1.paused.includes('scalp-5s') : !ctl1.paused.includes('scalp-5s'))
  await page.getByTestId('pause-toggle').click()
  await page.waitForFunction(b => document.querySelector('[data-testid=pause-toggle]')?.textContent?.trim() === b, before, { timeout: 15000 })
  check('pause state restored', true)

  const frozen = await page.request.post(`${base}/api/system/mission-control/pause`, { data: { book: 'strategy', paused: true } })
  check('frozen books cannot be paused', frozen.status() === 400)
  }
  check('no page errors', errors.length === 0, errors.join('; '))
} catch (e) {
  check('acceptance run', false, String(e))
} finally {
  await browser.close()
}
const failed = results.filter(r => !r.ok).length
console.log(`${results.length - failed}/${results.length} passed`)
process.exit(failed ? 1 : 0)
