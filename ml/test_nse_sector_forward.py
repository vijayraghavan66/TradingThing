from datetime import date, datetime, timedelta
import sqlite3

import pandas as pd
import pytest

from nse_sector_forward import rank
from swing_forward import Book, DELAY, IST, WINDOW, schedule, sessions
from test_swing_forward import quote


def test_sector_rank_rejects_missing_context_and_masks_actions():
    day = date(2026,12,11)
    dates = [d for d,_ in sessions('nse',day-timedelta(days=145),day-timedelta(days=1))][-66:]
    names = ['TCS.NS','INFY.NS']
    rows = []
    for i,d in enumerate(dates):
        a = 100+i*.2+(-1)**i*.1
        b = 100+i*.6+(-1)**i*.2
        rows.extend([(d,s,p,p+1,p-1,p,1000) for s,p in zip(names,[a,b])])
    frame = pd.DataFrame(rows,columns=['day','symbol','o','h','l','c','v'])
    actions = {'covered': {s:{'events':[]} for s in names}}
    assert rank(frame,day,names,actions) == (['INFY.NS'],dates[-1])
    actions['covered']['INFY.NS']['events'] = [{'date':str(day)}]
    assert rank(frame,day,names,actions) == ([],dates[-1])
    with pytest.raises(ValueError,match='Incomplete common panel'):
        rank(frame.drop(0),day,names,actions)
    del actions['covered']['TCS.NS']
    with pytest.raises(ValueError,match='corporate_actions_unavailable'):
        rank(frame,day,names,actions)


def test_tomorrow_schedule_benchmark_and_recovery(tmp_path):
    open_time = datetime(2026,12,11,9,15,tzinfo=IST).timestamp()
    origin = datetime(2026,12,10,12,0,tzinfo=IST).timestamp()
    assert not schedule('nse',origin,open_time-1)
    assert schedule('nse',origin,open_time)[-1][1] == open_time
    path = tmp_path/'swing.sqlite3'
    db = sqlite3.connect(path)
    b = Book(db,'nse',origin)
    b.plan(open_time,open_time,[],date(2026,12,10),['TCS.NS','INFY.NS'])
    b.step({'TCS.NS':quote(open_time,depth=100000)},open_time+DELAY)
    assert not b.positions('passive')
    db.close()
    db = sqlite3.connect(path)
    b = Book(db,'nse',open_time+DELAY)
    assert b.started == origin
    b.step({'TCS.NS':quote(open_time+DELAY,depth=100000)},open_time+DELAY)
    assert list(b.positions('passive')) == ['TCS.NS']
    assert not b.positions('strategy')
    b.step({'INFY.NS':quote(open_time+WINDOW,depth=100000)},open_time+WINDOW)
    assert list(b.positions('passive')) == ['TCS.NS']
    assert b.report({},open_time+WINDOW)['passive']['plan']['state'] == 'window_closed'
    assert db.execute('pragma integrity_check').fetchone()[0] == 'ok'
    db.close()
