"""Isolated delivery rotation from delayed, matched NSE ensemble forecasts."""
from contextlib import closing
import json
import math
import sqlite3

from app.intel.ensemble_paper import MODEL
from app.intel.model_paper import DELAY, MAX_PUBLICATION_AGE
from app.intel.paper_market import NSE
from app.intel.rotation import CAPITAL, LIMITS, compare
from app.intel.shadow import ShadowBook
from app.intel.signal import StandardSignal


class RotationForward:
    def __init__(self, home, upstream):
        self.book = ShadowBook(str(home/'rotation.sqlite3'))
        self.upstream = upstream
        self.pending = {}
        for limit in LIMITS:
            self.book.create(self.name(limit), 'nse', CAPITAL)
        self.book.db.execute('''create table if not exists rotation_cycles(
            id integer primary key, at real not null, payload text not null)''')

    @staticmethod
    def name(limit):
        return f'marketwide-nse-v2-rotation-{limit}'

    def held(self):
        return {s for limit in LIMITS for s in self.book.open_positions(self.name(limit))}

    def prepare(self, inbox, now):
        self.pending = {s: pair for s,pair in self.pending.items() if not pair[1]['signal'].expired(now)}
        recent = inbox.execute('''select symbol,version,feature_ts,published,expires,expected,anchor
            from paper_publications where model=? and published between ? and ? order by id''',
            (MODEL, now-MAX_PUBLICATION_AGE,now)).fetchall()
        with closing(sqlite3.connect(self.upstream.resolve().as_uri()+'?mode=ro', uri=True, timeout=3)) as db:
            for symbol, version, ts, published, expires, estimate, anchor in recent:
                if not all(map(math.isfinite,(anchor, estimate))) or anchor<=0 or estimate <= -1 or not 300<=published-ts<=1200:
                    continue
                if symbol in self.pending and self.pending[symbol][1]['signal'].created_at>=published:
                    continue
                if not NSE.entry_session(now, expires) or expires-now<120:
                    continue
                bars = db.execute("""select ts,c from bars where market='nse' and symbol=?
                    and source='upstox_v3' and ts between ? and ? order by ts""", (symbol,ts-145*60,ts)).fetchall()
                if len(bars)!=30 or any(t!=ts-(29-i)*300 or not math.isfinite(c) or c<=0
                                        for i,(t,c) in enumerate(bars)):
                    continue
                signal = StandardSignal('BUY' if estimate>0 else 'HOLD', symbol,'nse','tree-consensus-rotation',
                                        version,estimate,int(expires-ts-300),0,None,'experimental',
                                        'matched tree consensus',None,published,min(expires-120,published+MAX_PUBLICATION_AGE))
                self.pending[symbol] = now+DELAY, dict(signal=signal, closes=[c for _,c in bars], estimate=estimate, anchor=anchor)
        return set(self.pending)

    def step(self, live, now, entries):
        if not NSE.session_open(now):
            return
        eligible = {s: outlook for s,(due,outlook) in self.pending.items()
                    if s in live and live[s].epoch>=due and not outlook['signal'].expired(now)
                    and live[s].ask <= live[s].bid*(1+NSE.max_spread)
                    and live[s].turnover >= NSE.min_turnover}
        reports = compare(self.book, live, eligible, now, True, allow_entries=entries, max_entry=NSE.lot/1_000_000)
        if eligible or self.held() or any(x['exits'] for x in reports.values()):
            self.book.db.execute('insert into rotation_cycles(at,payload) values(?,?)',
                                 (now,json.dumps(reports,allow_nan=False)))
