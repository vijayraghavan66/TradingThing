import pandas as pd
from peer_rank_walk_forward import prepare


def bars():
    start = int(pd.Timestamp('2026-12-05 00:00:00Z').timestamp())
    return pd.DataFrame([
        dict(symbol=f's{s}', ts=start+300*i, o=100+i*.1+s, c=100.1+i*.1+s,
             h=101+i*.1+s, l=99+i*.1+s, v=10+i)
        for s in range(8) for i in range(60)
    ]).reset_index(drop=True)


def test_labels_use_delayed_open_and_completed_exit():
    data = bars()
    frame = prepare(data, 'crypto', 6, data.ts.max()+300)
    row = frame.iloc[0]
    raw = data.set_index(['symbol','ts'])
    assert row.entry == raw.loc[(row.symbol, row.ts+600), 'o']
    assert row.exit == raw.loc[(row.symbol, row.ts+2100), 'c']
    assert row.label_at == row.ts+2400
    assert prepare(data, 'crypto', 6, row.label_at-1).empty


def test_missing_future_bar_cannot_improve_the_rank_cohort():
    data = bars()
    frame = prepare(data, 'crypto', 6, data.ts.max()+300)
    t = frame.ts.min()
    broken = data[~((data.symbol=='s0') & (data.ts==t+900))]
    assert t not in set(prepare(broken,'crypto',6,data.ts.max()+300).ts)
