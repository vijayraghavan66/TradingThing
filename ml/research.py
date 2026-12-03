"""Walk-forward research: LightGBM/CatBoost + rule baselines, portfolio simulator with costs.
Isolated from the operational app. Usage: python research.py [--cat]"""
import json, sys, time
from pathlib import Path
import numpy as np, pandas as pd, lightgbm as lgb
import data_cache as dc

OUT = Path(__file__).parent / "artifacts"; OUT.mkdir(exist_ok=True)
# Fee assumptions (Kraken Pro spot base tier, to be verified against the account's actual tier; the
# operational app uses 0.26% taker). Scenarios are explicit, nothing is hidden.
SCEN = {"taker_0.40": dict(entry="taker", fee_e=0.0040, fee_x=0.0040, slip=0.0005),
        "maker_entry_0.25": dict(entry="maker", fee_e=0.0025, fee_x=0.0040, slip=0.0005),  # fills only if price trades through
        "app_taker_0.26": dict(entry="taker", fee_e=0.0026, fee_x=0.0026, slip=0.0005)}
LABEL_COST = 2 * (0.0040 + 0.0005)
CONFIGS = [(1, 1), (1, 3), (1, 5), (1, 15), (1, 30), (5, 5), (5, 15), (5, 30), (15, 15), (15, 30), (60, 60), (60, 240)]  # (tf_min, horizon_min)
CAP, MAXPOS = 1000.0, 3
SYMS = dc.SYMS

def feats(d):
    c = d.c; f = pd.DataFrame(index=d.index)
    for n in (1, 3, 6, 12, 24): f[f"ret{n}"] = c.pct_change(n)
    r = c.pct_change(); f["vol12"] = r.rolling(12).std(); f["vol48"] = r.rolling(48).std()
    for n in (10, 30, 200): f[f"ema{n}_dist"] = c / c.ewm(span=n, adjust=False).mean() - 1
    dl = c.diff(); g = dl.clip(lower=0).ewm(alpha=1/14, adjust=False).mean(); l = (-dl.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    f["rsi"] = 100 - 100 / (1 + g / l.replace(0, np.nan))
    m = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    f["macd_hist"] = (m - m.ewm(span=9, adjust=False).mean()) / c
    f["range"] = (d.h - d.l) / c; f["body"] = (c - d.o) / c
    f["vol_ratio"] = d.v / d.v.rolling(24).mean()
    f["brk20"] = c / d.h.rolling(20).max().shift(1) - 1
    f["hour"] = pd.to_datetime(d.t, unit="s").dt.hour
    return f.astype("float32")

def panel(tf, hmin):
    h = max(1, hmin // tf); parts = []
    for s in SYMS:
        d = dc.load(s, tf); f = feats(d)
        f["t"] = d.t.values; f["sym"] = s
        f["bar_seconds"] = tf * 60; f["ent_c"] = d.c.shift(-1)
        f["ent_t"] = d.t.shift(-1); f["ent_o"] = d.o.shift(-1); f["ent_l"] = d.l.shift(-1)
        f["ext_c"] = d.c.shift(-h); f["ext_t"] = d.t.shift(-h) + tf * 60
        parts.append(f)
    df = pd.concat(parts).dropna().reset_index(drop=True)
    df["fwd"] = df.ext_c / df.ent_o - 1
    df["y"] = np.where(df.fwd > LABEL_COST, 2, np.where(df.fwd < -LABEL_COST, 0, 1))
    return df.sort_values("ent_t").reset_index(drop=True), h

def simulate(sig, sc, market, exits=None):
    """Orders enter at the next bar open; existing holdings mark to observed bars.

    Maker entry is an OHLC touch proxy, not a guarantee of real queue priority.
    New makers are recorded only at bar close after a strict trade-through.
    """
    S = SCEN[sc]; cash = CAP; positions = {}; trades = []; curve = [CAP]; missed = 0
    if sig.empty:
        return metrics(trades, curve)
    def equity():
        return cash + sum(qty * marks[s] for s, (_, qty, _, _, _) in positions.items())

    def buy(r, px, t):
        nonlocal cash
        if r.sym in positions or len(positions) >= MAXPOS:
            return
        budget = min(cash, equity() / MAXPOS)
        if budget < 10:
            return
        qty = budget / (1 + S['fee_e']) / px
        cash -= budget
        positions[r.sym] = (r.ext_t, qty, budget, t, r.ext_c)

    entries = {t: list(rs.itertuples()) for t, rs in sig.groupby('ent_t', sort=False)}
    exit_signals = set() if exits is None else set(zip(exits.ent_t, exits.sym))
    exit_counts = {'strategy': 0, 'max_hold': 0}
    closes = {}
    marks = {}
    makers = []
    for t, bars in market.groupby('ent_t', sort=True):
        for symbol, mark in closes.items():
            marks[symbol] = mark
        for r in makers:
            if r.sym in positions or len(positions) >= MAXPOS or not r.ent_l < r.ent_o:
                missed += 1
                continue
            buy(r, r.ent_o, t)
        makers = []
        opens = dict(zip(bars.sym, bars.ent_o))
        sold = set()
        for sym, (exit_t, qty, cost, entry_t, exit_price) in list(positions.items()):
            strategy_exit = t < exit_t and (t, sym) in exit_signals and sym in opens
            if not strategy_exit and exit_t > t:
                continue
            if strategy_exit:
                exit_price = opens[sym]
            exit_counts['strategy' if strategy_exit else 'max_hold'] += 1
            sold.add(sym)
            proceeds = qty * exit_price * (1 - S['slip']) * (1 - S['fee_x'])
            cash += proceeds
            trades.append((proceeds - cost, (t - entry_t) / 60, cost))
            del positions[sym]
        for r in bars.itertuples():
            marks[r.sym] = r.ent_o
        for r in entries.get(t, ()):
            if r.sym in sold or (t, r.sym) in exit_signals:
                continue
            if S['entry'] == 'maker':
                if r.ext_t > t + r.bar_seconds:
                    makers.append(r)
                else:
                    missed += 1
            else:
                buy(r, r.ent_o * (1 + S['slip']), t)
        closes = dict(zip(bars.sym, bars.ent_c))
        curve.append(equity())
    for sym, (exit_t, qty, cost, entry_t, exit_price) in sorted(positions.items(), key=lambda item: item[1][0]):
        exit_counts['max_hold'] += 1
        proceeds = qty * exit_price * (1 - S['slip']) * (1 - S['fee_x'])
        cash += proceeds
        trades.append((proceeds - cost, (exit_t - entry_t) / 60, cost))
        del positions[sym]
        curve.append(equity())
    return dict(metrics(trades, curve, missed + len(makers)), exit_reasons=exit_counts)

def metrics(trades, eq, missed=0):
    if not trades: return dict(trades=0, net_return_pct=0.0, max_dd_pct=0.0, profit_factor=None, expectancy_pct=None, win_rate_pct=None, avg_hold_min=None, missed_maker=missed)
    pnl = np.array([t[0] for t in trades]); cost = np.array([t[2] for t in trades]); e = np.array(eq)
    gp, gl = pnl[pnl > 0].sum(), -pnl[pnl < 0].sum()
    return dict(trades=len(pnl), net_return_pct=round((e[-1] / CAP - 1) * 100, 3),
                max_dd_pct=round(float(((np.maximum.accumulate(e) - e) / np.maximum.accumulate(e)).max() * 100), 3),
                profit_factor=round(gp / gl, 3) if gl > 0 else None, expectancy_pct=round(float((pnl / cost).mean() * 100), 4),
                win_rate_pct=round(float((pnl > 0).mean() * 100), 1), avg_hold_min=round(float(np.mean([t[1] for t in trades])), 1), missed_maker=missed)

def buy_hold(t0, t1):
    ret = []
    for s in SYMS:
        d = dc.load(s, 1); d = d[(d.t >= t0) & (d.t < t1)]
        ret.append(d.c.iloc[-1] * 0.9995 * 0.996 / (d.o.iloc[0] * 1.0005 * 1.004) - 1)
    return round(float(np.mean(ret)) * 100, 3)

def rules(df):
    vol = df.vol48 * np.sqrt(12)
    mom = df.ret12 > 2 * vol
    return {"momentum": mom, "mean_reversion": df.rsi < 25, "vol_breakout": (df.brk20 > 0) & (df.vol_ratio > 1.5),
            "regime_momentum": mom & (df.ema200_dist > 0), "regime_meanrev": (df.rsi < 25) & (df.ema200_dist > 0)}

def fit(kind, X, tr, va):
    if kind == "lgbm":
        m = lgb.LGBMClassifier(objective="multiclass", n_estimators=300, learning_rate=0.05, num_leaves=15, min_child_samples=100,
                               subsample=.8, subsample_freq=1, colsample_bytree=.8, class_weight="balanced", n_jobs=8, verbose=-1)
        m.fit(tr[X], tr.y, eval_set=[(va[X], va.y)], callbacks=[lgb.early_stopping(30, verbose=False)]); return m
    from catboost import CatBoostClassifier
    m = CatBoostClassifier(iterations=300, learning_rate=0.05, depth=6, loss_function="MultiClass", auto_class_weights="Balanced",
                           thread_count=8, verbose=0, early_stopping_rounds=30, classes_count=3)
    m.fit(tr[X], tr.y, eval_set=(va[X], va.y)); return m

def score(m, d, X, label=2):
    p = m.predict_proba(d[X]); cls = list(m.classes_); return p[:, cls.index(label)] if label in cls else np.zeros(len(d))

def run_config(tf, hmin, kinds):
    df, h = panel(tf, hmin); X = [c for c in df.columns if c not in ("t", "sym", "ent_t", "ent_o", "ent_l", "ent_c", "bar_seconds", "ext_c", "ext_t", "fwd", "y")]
    t0, t1 = df.ent_t.min(), df.ent_t.max(); dev = t0 + 0.8 * (t1 - t0); span = dev - t0
    wins = [(t0 + a * span, t0 + b * span) for a, b in [(.4, .55), (.55, .7), (.7, .85), (.85, 1.0)]]
    final = (dev, df.ext_t.max() + 1)
    stride = 5 if tf == 1 else 1
    def train_val(cut):                                   # purge: exit time must precede the test window start
        tr = df[df.ext_t <= cut]; vs = tr.ent_t.quantile(.85)
        return tr[tr.ext_t <= vs].iloc[::stride], tr[tr.ent_t > vs].iloc[::max(1, stride)]
    def segment(a, b):
        return df[(df.ent_t >= a) & (df.ent_t < b)]

    def sim(signals, scenario, windows, exits=None):
        market = pd.concat([segment(a, b) for a, b in windows])
        clean = pd.concat([signals[(signals.ent_t >= a) & (signals.ext_t < b)] for a, b in windows])
        return simulate(clean, scenario, market, exits)

    rule_exits = {
        'momentum': df.ret12 < 0, 'mean_reversion': df.rsi >= 50,
        'vol_breakout': df.ret12 < 0,
        'regime_momentum': (df.ret12 < 0) | (df.ema200_dist <= 0),
        'regime_meanrev': (df.rsi >= 50) | (df.ema200_dist <= 0),
    }

    res = {"provenance": "Binance public USDT pairs: Kraken USD proxy, not exchange-specific validation",
           "score_calibration": "uncalibrated", "tf": tf, "h_min": hmin, "rows": len(df)}
    te = segment(*final)
    rl = rules(df)
    res["rules"] = {n: {sc: {"wf": sim(df[rule], sc, wins, df[rule_exits[n]]),
                             "test": sim(df[rule], sc, [final], df[rule_exits[n]])} for sc in SCEN} for n, rule in rl.items()}
    res["majority_acc_test"] = round(float(te.y.value_counts(normalize=True).max()), 3)
    res["ml"] = {}
    for kind in kinds:
        t = time.time(); oos = []
        for a, b in wins:
            tr, va = train_val(a); m = fit(kind, X, tr, va); w = df[(df.ent_t >= a) & (df.ent_t < b)].copy(); w["p"] = score(m, w, X); w["sell"] = score(m, w, X, 0); oos.append(w)
        oos = pd.concat(oos); best = None
        for th in (0.4, 0.5, 0.6):                         # threshold chosen on walk-forward only, never on test
            r = sim(oos[oos.p >= th], "taker_0.40", wins, oos[oos.sell >= th])["net_return_pct"]
            if best is None or r > best[1]: best = (th, r)
        th = best[0]; tr, va = train_val(final[0]); m = fit(kind, X, tr, va)
        te = te.copy(); te["p"] = score(m, te, X); te["sell"] = score(m, te, X, 0); pred_acc = float(((te.p >= .5).astype(int) * 2 == te.y.clip(upper=2).where(te.y == 2, 0)).mean())
        res["ml"][kind] = {"threshold": th, "best_iter": int(getattr(m, "best_iteration_", None) or m.get_best_iteration()),
                           "fit_seconds": round(time.time() - t, 1), "buy_precision_test": round(float((te[te.p >= th].y == 2).mean()), 3) if (te.p >= th).any() else None,
                           "buy_signals_test": int((te.p >= th).sum()),
                           "scenarios": {sc: {"wf": sim(oos[oos.p >= th], sc, wins, oos[oos.sell >= th]), "test": sim(te[te.p >= th], sc, [final], te[te.sell >= th]),
                                              "test_regime": sim(te[(te.p >= th) & (te.ema200_dist > 0)], sc, [final], te[te.sell >= th])} for sc in SCEN}}
        if kind == "lgbm":
            row = te[X].iloc[[0]]; lat = []
            for _ in range(300): s0 = time.perf_counter(); m.predict_proba(row); lat.append((time.perf_counter() - s0) * 1e3)
            res["ml"][kind]["infer_p50_ms"] = round(float(np.percentile(lat, 50)), 3)
            m.booster_.save_model(str(OUT / f"lgbm_{tf}m_{hmin}m.txt"))
    res["buy_hold_test_pct"] = buy_hold(final[0], final[1]); res["buy_hold_wf_pct"] = buy_hold(wins[0][0], wins[-1][1])
    res["windows"] = {"test_start": int(final[0]), "test_end": int(t1)}
    return res

if __name__ == "__main__":
    kinds = ["lgbm"] + (["catboost"] if "--cat" in sys.argv else [])
    only = [tuple(map(int, a.split(":"))) for a in sys.argv[1:] if ":" in a]
    out = []
    for tf, hm in (only or CONFIGS):
        t = time.time(); r = run_config(tf, hm, kinds); out.append(r)
        l = r["ml"]["lgbm"]["scenarios"]["taker_0.40"]["test"]
        print(f"tf={tf}m h={hm}m rows={r['rows']} lgbm test(taker) {l}  B&H={r['buy_hold_test_pct']}%  [{time.time()-t:.0f}s]", flush=True)
        (OUT / "research_results.json").write_text(json.dumps(out, indent=1))
