# Frozen swing source and independent research

The operational API and the deployed swing workers use separate source checkouts.
This bundle preserves the tested swing checkout's import dependencies without
silently replacing the operational backend at the repository root.

**Do not install these modules over the operational backend, start duplicate
workers, point research at live ledgers, or change existing launch services.**
No runtime state, credentials, data archive or model artifact is included.

`SOURCE_MANIFEST.json` records the originating commit and original source hashes.
Except for the four named research-only additions, dependency sources were verified
byte-for-byte against that commit. Personal project paths are replaced with generic
`/path/to/` placeholders during export. The four frozen strategy/scoring files
were not edited.

Use an existing Python environment satisfying the bundled backend requirements.
From the repository root:

```bash
PYTHONPATH=frozen-swing/backend:frozen-swing/ml python -m pytest \
  frozen-swing/ml/test_swing_discovery.py \
  frozen-swing/ml/test_swing_forward.py \
  frozen-swing/ml/test_nse_sector_forward.py \
  frozen-swing/ml/test_weekend_validation.py \
  frozen-swing/ml/test_nse_short_hold.py

PYTHONPATH=frozen-swing/backend:frozen-swing/ml python \
  frozen-swing/ml/weekend_validation.py /path/to/private/completed-daily-archive.json

PYTHONPATH=frozen-swing/backend:frozen-swing/ml python \
  frozen-swing/ml/nse_short_hold.py /path/to/private/completed-daily-archive.json
```

The research archive schema is the existing `nse_swing_archive.py` format:
official daily rows, a frozen core roster and a dated action response. It is
deliberately not committed. The diagnostic only prints results and never calls
the forward `Book`, a worker loop, an order API or a database writer.

The independent daily accounting includes the frozen new-entry loss gate,
retention band, whole-share/cash constraints and delivery costs. It does not
reproduce intraday execution availability, bid/ask depth or corporate-action
entitlements. Forty-session cadence cases are sensitivity research only; the
running strategy remains unchanged at twenty sessions.

See the [weekend review](../reports/weekend-validation-2026-12-11.md) for results,
power requirements, Monday scheduling and material limitations.

The independent short-hold diagnostic evaluates each session and compares
1/3/5-session per-lot limits with 1/5/20-session entry cadences, sector-centered
ranking, correlation-aware allocation and cost-gated capital rotation. It uses
previous completed-close features and next-open execution proxies, explicit
delivery fees plus 30/60 bp round-trip friction, purged fold boundaries and the
existing new-entry loss brake. Holding and signal-break exits are checked daily.
Scores centered within sectors are not a market-neutral portfolio; allocation
caps apply at entry, not after price drift. Cash days have unavailable invested
concentration, not zero HHI. All output trades are synthetic research records.

The [December 12 review](../reports/short-hold-research-2026-12-12.md) discloses
negative results, the sparse positive exception, static/unadjusted-data
limitations and actual Kraken paper performance. No new strategy is enabled
and no frozen worker or learning state is modified.
