from datetime import datetime, timezone
import json

from flash_replay import replay


def test_flash_replay_requires_cost_edge_and_delayed_fresh_exit(tmp_path):
    path = tmp_path / 'quotes.jsonl'
    events = []
    base = 1_800_000_000
    def quote(t, bid, ask, stamp=None):
        events.append(dict(channel='ticker', received=base+t, rows=[dict(bid=bid, ask=ask, bid_qty=2,
            ask_qty=1, timestamp=datetime.fromtimestamp(base+(t if stamp is None else stamp), timezone.utc).isoformat())]))
    quote(0, 100, 100.01)
    events.append(dict(channel='trade', received=base+1, rows=[dict(side='buy', qty=2)]))
    quote(2, 100.2, 100.21)  # Above trigger, but below fees.
    quote(3, 102, 102.01)  # Order is submitted, not filled here.
    quote(3.5, 103, 103.01)
    quote(9, 999, 1000, stamp=4)  # Stale apparent profit cannot fill.
    quote(10, 104, 104.01)
    path.write_text(''.join(json.dumps(r)+'\n' for r in events))
    result = replay(path, 5)
    assert (result['completed'], result['rejected_cost'], result['stale_or_invalid']) == (1, 1, 1)
    assert abs(result['realized_usd'] - (25/(103.01*1.0005*1.004)*104*.9995*.996-25)) < 1e-10
    assert replay(path, 15)['completed'] == 0
