from contextlib import closing
import sqlite3
from types import SimpleNamespace

import pytest

from app.intel.model_paper import CAPITAL, MODELS, ModelPaper


@pytest.fixture
def rig(tmp_path):
    source = tmp_path/'source.sqlite3'
    with closing(sqlite3.connect(source)) as db, db:
        db.executescript('''create table paper_publications(id integer primary key,model,version,symbol,
                            feature_ts,published,expires,anchor,expected);
                            create table predictions(version,symbol,ts,actual);''')
    path = tmp_path/'paper.sqlite3'
    return ModelPaper(path,source), path, source


def publish(source, model='lightgbm', ts=1000, expected=.03, expires=1250, anchor=100, symbol='BTC/USD'):
    with closing(sqlite3.connect(source)) as db, db:
        db.execute('insert into paper_publications values(null,?,?,?,?,?,?,?,?)',
                   (model,'v1-'+model,symbol,ts-300,ts,expires,anchor,expected))
        db.execute('insert into predictions values(?,?,?,null)',('v1-'+model,symbol,ts-300))


def quotes(now, bid=99.99, ask=100, depth=500, symbol='BTC/USD'):
    return {symbol: SimpleNamespace(epoch=now,bid=bid,ask=ask,depth=depth)}


@pytest.mark.parametrize('model', MODELS)
def test_forward_lifecycle_and_restart(rig, model):
    book,path,source = rig
    publish(source, model)
    book.step(quotes(1000),1000)
    book.step(quotes(1004),1004)
    book = ModelPaper(path,source)
    book.step(quotes(1004),1006)  # even a fresh quote must postdate the delay
    assert not book.held()
    book.step(quotes(1006),1006)
    book.step(quotes(1006),1006)  # idempotent
    assert book.held() == {'BTC/USD'}
    book.step({},1250)  # time exit queues without inventing a price
    book.step(quotes(1256,depth=1),1256)
    assert book.held()
    assert next(b for b in book.report({},1256)['books'] if b['model']==model)['equity'] is None
    book.step(quotes(1257,bid=102.99,ask=103),1257,entries=False)
    assert not book.held()
    with closing(sqlite3.connect(source)) as db, db:
        db.execute('update predictions set actual=.03')
    book.step({},1260)
    report = book.report({},1260,after=0)
    assert {e['action'] for e in report['events']} == {'FORECAST','BUY','EXIT_PENDING','EXIT_BLOCKED','SELL','SETTLED'}
    assert any(e['reason']=='insufficient_exit_depth' for e in report['events'])
    v, = report['versions']
    assert v['entries'] == v['exits'] == v['settled'] == 1
    b = next(b for b in report['books'] if b['model']==model)
    assert b['equity'] == b['cash'] == CAPITAL+b['realized'] > CAPITAL
    assert b['realized'] == v['net_realized'] and b['fees'] == v['fees'] > 0
    assert all(p['cash']==CAPITAL and not p['fees'] for p in report['books'] if p['model']!=model)


def test_freshness_cost_depth_and_disabled(rig):
    book,_,source = rig
    for m in MODELS:
        publish(source,m,expected=.001 if m=='catboost' else .04)
    book.step(quotes(1000),1000)
    book.step(quotes(1006,bid=99.99,ask=100,depth=20),1006)
    publish(source,ts=1010,expected=.0001)
    book.step(quotes(1010),1010)
    book.step(quotes(1016),1016)
    publish(source,ts=1017)
    book.step({},1110)
    publish(source,ts=1115,expires=1400)
    book.step({},1116,entries=False)
    reasons = [e['reason'] for e in book.report({},1116)['events'] if e['action']=='HOLD']
    assert reasons.count('spread_or_depth')==3
    assert {'stale_forecast','edge_below_cost_and_buffer','entries_disabled'} <= set(reasons)
    assert not book.held()


def test_negative_forecast_closes_at_loss_after_delay(rig):
    book,path,source = rig
    publish(source)
    book.step(quotes(1000),1000)
    book.step(quotes(1006),1006)
    publish(source,ts=1050,expected=-.01)
    book.step(quotes(1050),1050)
    book.step(quotes(1054),1054)
    assert book.held()
    book.step(quotes(1056,bid=98.99,ask=99),1056)
    b = next(b for b in ModelPaper(path,source).report({},1056)['books'] if b['model']=='lightgbm')
    assert not b['positions'] and b['cash'] == CAPITAL+b['realized'] < CAPITAL


def test_reprices_at_target_relative_to_new_quote(rig):
    book,_,source = rig
    publish(source)
    book.step(quotes(1000),1000)
    book.step(quotes(1006,bid=102.98,ask=103),1006)
    assert not book.held()
    assert book.report({},1006)['events'][0]['reason']=='edge_below_cost_and_buffer'
