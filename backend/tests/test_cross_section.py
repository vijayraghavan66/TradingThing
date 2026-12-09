from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo

from app.intel.cross_section import MODEL, initialize, publish, performance
from app.intel.ensemble_paper import MODEL as CONSENSUS
from app.intel.learning import connect
from app.intel.model_paper import ModelPaper
from app.intel.nse_model_worker import Quote
from app.intel.paper_market import NSE, UNIT


def test_peer_cohort_to_delayed_round_trip_and_settlement(tmp_path):
    origin = int(datetime(2026,12,9,11,0,tzinfo=ZoneInfo('Asia/Kolkata')).timestamp())
    now = origin+310
    expiry = origin+900
    with closing(connect(tmp_path/'ensemble')) as ensemble, closing(connect(tmp_path/'bars')) as bars, \
            closing(connect(tmp_path/'ranked')) as ranked:
        initialize(ensemble)
        initialize(ranked)
        with bars, ensemble:
            for i in range(21):
                symbol = f'S{i:02}.NS'
                prices = [100 + .1*j + ((-1)**j)*.05 for j in range(13)]
                if i == 20:
                    prices.pop()  # real gaps do not become flat bars
                bars.executemany('insert into bars values(?,?,?,?,?,?,?,?,?)',
                                 [('nse',symbol,origin-3600+j*300,p,p,p,p,1000,'upstox_v3') for j,p in enumerate(prices)])
                ensemble.execute('insert into paper_publications values(null,?,?,?,?,?,?,?,?)',
                                 (CONSENSUS,'v1',symbol,origin,now,expiry,101.25,.06 if i<3 else -.01))
        assert publish(ensemble,bars,ranked,now,now-1,set()) == 20
        assert publish(ensemble,bars,ranked,now+1,now-1,set()) == 0
        assert ranked.execute("select symbol from ranking where decision='shortlisted'").fetchall() == [('S00.NS',)]
        assert ranked.execute("select count(*) from ranking where decision='correlated'").fetchone()[0] == 2
        assert ranked.execute('select expected from paper_publications').fetchone() == (.06,)
        book = ModelPaper(tmp_path/'ranked'/'portfolio.db',tmp_path/'ranked'/'learning.db',NSE,models=(MODEL,))
        def quote(t, bid):
            return {'S00.NS':Quote(t,bid,bid+.03,20_000,20_000_000)}
        book.step(quote(now,101.20),now)
        book.step(quote(now,101.20),now+5)  # still pre-delay timestamp
        assert not book.held()
        book.step(quote(now+6,101.20),now+6)
        assert book.held() == {'S00.NS'}
        book.step({},expiry)
        book.step(quote(expiry+6,104),expiry+6)
        assert not book.held()
        with closing(book.connect()) as ledger:
            row = ledger.execute("select pnl from fills where side='SELL'").fetchone()
            assert row[0] > 0
            metrics = performance(ledger,ranked)
            assert metrics['realized_inr'] == row[0]/UNIT and metrics['closes'] == 1
            assert metrics['sampled_drawdown'] is None
        with ensemble:
            ensemble.execute('insert into predictions values(?,?,?,?,?,?,?,?,?)',
                             ('v1','nse','S00.NS',origin,expiry-300,.06,'BUY','fixture',.02))
        publish(ensemble,bars,ranked,expiry+10,now-1,set())
        book.step({},expiry+11)
        with closing(book.connect()) as ledger:
            assert ledger.execute('select actual from forecasts').fetchone()[0] == .02


def test_incomplete_peers_do_not_block_held_exit(tmp_path):
    with closing(connect(tmp_path/'ensemble')) as ensemble, closing(connect(tmp_path/'bars')) as bars, \
            closing(connect(tmp_path/'ranked')) as ranked:
        initialize(ensemble)
        initialize(ranked)
        ensemble.execute('insert into paper_publications values(null,?,?,?,?,?,?,?,?)',
                         (CONSENSUS,'v1','A.NS',1000,1310,2000,100,-.01))
        assert publish(ensemble,bars,ranked,1312,1300,{'A.NS'}) == 0
        assert ranked.execute('select expected from paper_publications').fetchone() == (-.01,)
        assert ranked.execute('select count(*) from ranking').fetchone() == (0,)
