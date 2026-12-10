from datetime import datetime
from zoneinfo import ZoneInfo

from nse_profit_protection import Bar, Experiment, histories, summary


def epoch(clock):
    return int(datetime.fromisoformat('2026-12-10T'+clock).replace(tzinfo=ZoneInfo('Asia/Kolkata')).timestamp())


def test_watermark_is_causal_and_charges_sell_fee():
    t = epoch('11:30')
    book = Experiment('watermark', 90000, {'ABC':10})
    for offset, price in ((0,1000),(300,1100),(600,1060)):
        book.signal(t+offset,{'ABC':[Bar(price,price,price,price,100)]})
    assert book.pending and book.qty == {'ABC':10}
    quote = {'ABC':(t+600,1058,1060,100_000)}
    book.execute(t+605, quote)
    assert not book.events
    book.execute(t+607, {'ABC':(t+607,1058,1060,1)})
    assert not book.events
    book.execute(t+608, {'ABC':(t+608,1058,1060,100_000)})
    assert not book.qty and book.events[0]['fee'] > 0


def test_missing_interval_does_not_bridge():
    t = epoch('11:30')
    b = Bar(10,10,10,10,1)
    assert len(histories({t:{'X':b},t-600:{'X':b}},t,('X',))['X']) == 1
    assert not histories({t:{'X':b}},t,('X','Y'))


def test_rotation_is_atomic_if_costs_fail():
    t = epoch('11:30')
    book = Experiment('rotation', 0, {'X':10, 'Y':10})
    del book.qty['Y']
    book.pending = (t,{'X':10},{'Y':(10,.0001)})
    book.execute(t+8,{s:(t+8,100,100.1,10000) for s in ('X','Y')})
    assert book.qty == {'X':10} and book.cash == 0
    assert book.events[0]['result'] == 'below_cost_buffer'


def test_rotation_can_replace_and_never_spends_unreserved_cash():
    t = epoch('11:30')
    book = Experiment('rotation', 0, {'X':100,'Y':100})
    del book.qty['Y']
    book.pending = (t,{'X':100},{'Y':(100,.03)})
    book.execute(t+8,{s:(t+8,100,100.1,20000) for s in ('X','Y')})
    assert 0 < book.qty['Y'] < 100 and 'X' not in book.qty and book.cash >= 0
    assert [v['result'] for v in book.events] == ['SELL','BUY']
    assert book.reentry_after == t+3608


def test_missing_quote_expires_without_fabricating_trade():
    t = epoch('11:30')
    book = Experiment('watermark', 100, {'X':10})
    book.pending = (t,{'X':10},{})
    book.execute(t+601,{})
    assert book.qty == {'X':10}
    assert summary({'hold':Experiment('hold',100,{'X':10}),'test':book})['test']['blocked'] == 1
