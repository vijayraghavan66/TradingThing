from contextlib import closing
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo
import sqlite3

from app.intel.intraday_paper import connect_inbox
from app.intel.nse_model_worker import Quote
from app.intel.rotation_forward import RotationForward


def test_rotation_lane_requires_post_delay_depth_and_reuses_ledger(tmp_path):
    now = int(datetime(2026, 12, 9, 12, 0, 10, tzinfo=ZoneInfo('Asia/Kolkata')).timestamp())
    ts = now - 310
    source = tmp_path/'upstream.db'
    with closing(sqlite3.connect(source)) as db, db:
        db.execute('create table bars(market,symbol,ts,c,source)')
        db.executemany('insert into bars values(?,?,?,?,?)',
                       (('nse','X.NS',ts-i*300,100,'upstox_v3') for i in range(30)))
    with closing(connect_inbox(tmp_path/'inbox.db')) as db, db:
        db.execute('insert into paper_publications values(null,?,?,?,?,?,?,?,?)',
                   ('tree-consensus','v1','X.NS',ts,now,now+1500,100,.08))
        lane = RotationForward(tmp_path, source)
        assert lane.prepare(db, now) == {'X.NS'}
        lane.step({'X.NS': Quote(now+4,99.99,100,50000,10_000_000)},now+5,True)
        assert not lane.held()
        lane.step({'X.NS': Quote(now+5,99.99,100,50000,1)},now+5,True)
        assert not lane.held()
        lane.step({'X.NS': Quote(now+6,103.99,104,50000,10_000_000)},now+6,True)
        assert not lane.held()  # original target, not a new +8% from the delayed ask
        lane.step({'X.NS': Quote(now+7,99.99,100,50000,10_000_000)},now+7,True)
        assert lane.held() == {'X.NS'}
        lane.book.db.close()
        lane = RotationForward(tmp_path, source)
        assert lane.held() == {'X.NS'}
        lane.step({'X.NS': Quote(now+8,95,95.01,50000,10_000_000)},now+8,False)
        assert not lane.held()
        summary = lane.book.summary(lane.name(5), {})
        assert Decimal(summary['cash']) == Decimal('100000') + Decimal(summary['realized'])
        assert Decimal(summary['realized']) < 0
        lane.book.db.close()
