from datetime import date, datetime, timedelta, timezone
import sqlite3

import pytest

from app.intel.experimental_promotion import review, rollback


def test_forward_evidence_and_rollback_are_append_only():
    db = sqlite3.connect(':memory:')
    lane = 'experimental:nse:trees'
    now = datetime(2026, 12, 9, tzinfo=timezone.utc).timestamp()
    days = [str(date(2026, 10, 1) + timedelta(days=i)) for i in range(20)]
    assert not review('v1', db, lane, 'v2', 'v1', {d:(0,0,0) for d in days}, now)
    manifest = {d:(10,1,2) for d in days}
    assert review('v1', db, lane, 'v2', 'v1', manifest, now)
    assert not review('v1', db, lane, 'v2', 'v1', manifest, now)
    assert rollback(db, lane, now+1, 'frozen challenger comparison')
    assert not rollback(db, lane, now+1, 'already restored')
    assert db.execute('select version,kind from experiment_version_events order by id').fetchall() == [
        ('v2','promotion'), ('v1','rollback')]
    with pytest.raises(ValueError):
        review('v1', db, 'operational', 'v2', 'v1', manifest, now)
