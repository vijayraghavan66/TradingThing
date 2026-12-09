"""Read-only retrospective audit of ranking recorded point-in-time forecasts.

Candle settlement is a gross reference, not an executed return. Missing outcomes
never affect which names were shortlisted.
"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import statistics
from tempfile import TemporaryDirectory

from app.intel.cross_section import initialize, publish, readonly
from app.intel.learning import connect


def audit(ensemble, bars, scratch, since, until):
    initialize(scratch)
    # Recreate opportunities on a fixed clock using only publications then available.
    for now in range(since, until, 15):
        publish(ensemble, bars, scratch, now, since, set())
    # Outcomes are looked up only after ranking; absent settlements remain absent.
    samples = {}
    for origin,horizon,symbol,tier,version in scratch.execute(
            'select origin,horizon,symbol,decision,source_version from ranking order by origin,horizon,symbol'):
        if origin+horizon+300 > until:
            continue
        row = ensemble.execute('select actual from predictions where market=? and version=? and symbol=? and ts=? and target=?',
                               ('nse',version,symbol,origin,origin+horizon)).fetchone()
        samples.setdefault((origin,horizon), []).append((tier,row[0] if row else None))
    gross, peers = [], []
    ranked = matched = 0
    for rows in samples.values():
        selected = [value for tier,value in rows if tier == 'shortlisted']
        ranked += len(selected)
        matched += sum(value is not None for value in selected)
        if not selected or any(value is None for _,value in rows):
            continue  # identical decision clocks and complete outcomes for both sides
        gross.append(statistics.mean(selected))
        peers.append(statistics.mean(value for _,value in rows))
    return dict(since=since, until=until, cohorts=len(samples), shortlisted=ranked,
                shortlisted_with_candle_outcome=matched, complete_matched_cohorts=len(gross),
                mean_shortlisted_gross=statistics.mean(gross) if gross else None,
                mean_equal_weight_peer_gross=statistics.mean(peers) if peers else None,
                cash_return=0, execution_verified=False)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('ensemble', type=Path)
    p.add_argument('bars', type=Path)
    p.add_argument('--since', type=int, required=True)
    p.add_argument('--until', type=int, required=True)
    a = p.parse_args()
    if not 0 < a.until-a.since <= 86400:
        p.error('Provide a positive window of at most one day')
    with TemporaryDirectory() as tmp, closing(connect(Path(tmp))) as scratch, \
            closing(readonly(a.ensemble)) as ensemble, closing(readonly(a.bars)) as bars:
        print(json.dumps(audit(ensemble,bars,scratch,a.since,a.until),allow_nan=False))


if __name__ == '__main__':
    main()
