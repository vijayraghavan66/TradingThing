"""Standalone LightGBM BUY/SELL/HOLD classifier on Kraken public OHLC.
Isolated: no imports from app/, no database access. Paper research only."""
import json, time, sys
from pathlib import Path
import numpy as np, pandas as pd, requests, lightgbm as lgb
from sklearn.metrics import classification_report, confusion_matrix

PAIRS = {"XBTUSD": "BTC", "ETHUSD": "ETH", "SOLUSD": "SOL", "ADAUSD": "ADA", "DOGEUSD": "DOGE",
         "DOTUSD": "DOT", "LINKUSD": "LINK", "XRPUSD": "XRP", "LTCUSD": "LTC"}
INTERVAL, HORIZON = 60, 6               # 1h bars, 6-bar forward window
FEE, SLIP = 0.0026, 0.0005              # Kraken taker fee/side; assumed spread+slippage/side
COST = 2 * (FEE + SLIP)                 # round-trip cost fraction
OUT = Path(__file__).parent / "artifacts"; OUT.mkdir(exist_ok=True)
CLS = {0: "SELL", 1: "HOLD", 2: "BUY"}

def fetch(pair):
    r = requests.get("https://api.kraken.com/0/public/OHLC", params={"pair": pair, "interval": INTERVAL},
                     timeout=20, proxies={"http": None, "https": None}).json()
    assert not r["error"], r["error"]
    rows = next(v for k, v in r["result"].items() if k != "last")
    df = pd.DataFrame(rows, columns="t o h l c vwap v n".split()).astype(float)
    df["t"] = df["t"].astype(int); return df.iloc[:-1]   # drop incomplete last bar

def features(d):
    c, f = d["c"], pd.DataFrame(index=d.index)
    for n in (1, 3, 6, 12, 24): f[f"ret{n}"] = c.pct_change(n)
    f["vol12"] = c.pct_change().rolling(12).std(); f["vol48"] = c.pct_change().rolling(48).std()
    for n in (10, 30): f[f"ema{n}_dist"] = c / c.ewm(span=n, adjust=False).mean() - 1
    dl = c.diff(); g = dl.clip(lower=0).ewm(alpha=1/14, adjust=False).mean(); ls = (-dl.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    f["rsi"] = 100 - 100 / (1 + g / ls.replace(0, np.nan))
    m = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    f["macd_hist"] = (m - m.ewm(span=9, adjust=False).mean()) / c
    f["range"] = (d["h"] - d["l"]) / c; f["body"] = (c - d["o"]) / c
    f["vol_ratio"] = d["v"] / d["v"].rolling(24).mean()
    f["hour"] = pd.to_datetime(d["t"], unit="s").dt.hour
    return f

def build():
    parts = []
    for p, name in PAIRS.items():
        d = fetch(p).reset_index(drop=True); f = features(d)
        f["fwd"] = d["c"].shift(-HORIZON) / d["c"] - 1
        f["t"], f["sym"] = d["t"], name; f["close"] = d["c"]
        parts.append(f); time.sleep(1)
    df = pd.concat(parts).dropna().sort_values(["t", "sym"]).reset_index(drop=True)
    df["y"] = np.where(df.fwd > COST, 2, np.where(df.fwd < -COST, 0, 1))
    return df

def main():
    df = build(); X = [c for c in df.columns if c not in ("fwd", "t", "sym", "y", "close")]
    ts = np.sort(df.t.unique()); gap = HORIZON * INTERVAL * 60
    t1, t2 = ts[int(len(ts) * .6)], ts[int(len(ts) * .8)]
    tr = df[df.t < t1 - gap]; va = df[(df.t >= t1) & (df.t < t2 - gap)]; te = df[df.t >= t2]   # purged gaps
    print(f"rows total={len(df)} train={len(tr)} val={len(va)} test={len(te)}")
    print("span", *(pd.to_datetime(df.t.agg(["min", "max"]), unit="s").astype(str)))
    print("test class mix", te.y.map(CLS).value_counts().to_dict())
    m = lgb.LGBMClassifier(objective="multiclass", n_estimators=400, learning_rate=0.03, num_leaves=15,
                           min_child_samples=40, subsample=.8, subsample_freq=1, colsample_bytree=.8,
                           class_weight="balanced", n_jobs=4, verbose=-1)
    m.fit(tr[X], tr.y, eval_set=[(va[X], va.y)], callbacks=[lgb.early_stopping(30, verbose=False)])
    print("best_iteration", m.best_iteration_)
    p = m.predict_proba(te[X]); pred = p.argmax(1)
    print(classification_report(te.y, pred, target_names=list(CLS.values()), zero_division=0))
    print("confusion (rows true SELL/HOLD/BUY):\n", confusion_matrix(te.y, pred, labels=[0, 1, 2]))
    base = te.y.map(CLS).value_counts(normalize=True).max(); print(f"accuracy={np.mean(pred==te.y):.3f} majority-baseline={base:.3f}")
    # Long-only net backtest: take BUY signals, hold HORIZON bars, pay round-trip cost. Overlapping trades; per-trade stats.
    b = te[pred == 2]; net = b.fwd - COST
    allnet = te.fwd
    print(f"BUY trades={len(b)} mean_net={net.mean()*100:.3f}% win_rate={(net>0).mean()*100:.1f}% sum_net={net.sum()*100:.1f}% "
          f"| unconditional mean fwd return={allnet.mean()*100:.3f}% (no cost)")
    # inference benchmark
    row = te[X].iloc[[0]]; batch = te[X]
    for _ in range(50): m.predict_proba(row)
    lat = []
    for _ in range(1000):
        s = time.perf_counter(); m.predict_proba(row); lat.append((time.perf_counter() - s) * 1e3)
    s = time.perf_counter(); m.predict_proba(batch); bt = time.perf_counter() - s
    bench = {"single_p50_ms": float(np.percentile(lat, 50)), "single_p95_ms": float(np.percentile(lat, 95)),
             "batch_rows": len(batch), "batch_rows_per_sec": len(batch) / bt}
    print("inference", json.dumps(bench))
    m.booster_.save_model(str(OUT / "crypto_lgbm.txt"))
    (OUT / "metrics.json").write_text(json.dumps({"features": X, "cost": COST, "horizon": HORIZON, "bench": bench}, indent=1))

if __name__ == "__main__": main()
