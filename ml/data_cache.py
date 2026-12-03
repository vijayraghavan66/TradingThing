"""Persistent incremental 1m OHLCV cache from Binance public data archive (data.binance.vision).
Provenance: free public archive, USDT pairs used as a research proxy for Kraken USD pairs
(Kraken's official OHLCVT archive is a manual Google Drive download and not scriptable).
Isolated from the operational app. Data lives in ml/data (git-ignored)."""
import io, json, sys, zipfile, datetime as dt
from pathlib import Path
import numpy as np, pandas as pd, requests

SYMS = ["BTC", "ETH", "SOL", "ADA", "DOGE", "DOT", "LINK", "XRP", "LTC"]
BASE = "https://data.binance.vision/data/spot/monthly/klines/{s}USDT/1m/{s}USDT-1m-{m}.zip"
DATA = Path(__file__).parent / "data"; DATA.mkdir(exist_ok=True)
COLS = ["t", "o", "h", "l", "c", "v"]

def months(n):
    d = dt.date.today().replace(day=1); out = []
    for _ in range(n):
        d = (d - dt.timedelta(days=1)).replace(day=1); out.append(d.strftime("%Y-%m"))
    return out[::-1]

def to_seconds(t):
    t = t.astype("int64")
    return np.where(t > 10**14, t // 10**6, np.where(t > 10**11, t // 10**3, t))  # us / ms / s

def fetch_month(s, m):
    r = requests.get(BASE.format(s=s, m=m), timeout=120, proxies={"http": None, "https": None})
    if r.status_code != 200: return None
    z = zipfile.ZipFile(io.BytesIO(r.content))
    raw = pd.read_csv(z.open(z.namelist()[0]), header=None, usecols=[0, 1, 2, 3, 4, 5])
    raw.columns = COLS; raw["t"] = to_seconds(raw["t"].values)
    return raw.astype({"o": "float64", "h": "float64", "l": "float64", "c": "float64", "v": "float64"})

def validate(d):
    d = d.drop_duplicates("t").sort_values("t").reset_index(drop=True)
    gaps = np.diff(d.t.values) // 60 - 1
    bad = ((d.h < d.l) | (d.c <= 0) | (d.o <= 0)).sum()
    return d, {"rows": len(d), "first": int(d.t.min()), "last": int(d.t.max()),
               "missing_1m_bars": int(gaps[gaps > 0].sum()), "max_gap_min": int(gaps.max()) if len(gaps) else 0,
               "invalid_rows": int(bad)}

def update(n_months=12):
    prov = {}
    for s in SYMS:
        f = DATA / f"{s}_1m.parquet"
        have = pd.read_parquet(f) if f.exists() else pd.DataFrame(columns=COLS)
        done = set(pd.to_datetime(have.t, unit="s").dt.strftime("%Y-%m")) if len(have) else set()
        cur = dt.date.today().strftime("%Y-%m")
        parts = [have] if len(have) else []
        for m in months(n_months):
            if m in done: continue          # incremental: only fetch missing months
            p = fetch_month(s, m)
            if p is not None: parts.append(p)
        d, rep = validate(pd.concat(parts)) if parts else (have, {})
        d[COLS].to_parquet(f); prov[s] = rep; print(s, rep, flush=True)
    (DATA / "provenance.json").write_text(json.dumps(
        {"source": "data.binance.vision monthly spot klines 1m, <SYM>USDT", "retrieved": dt.datetime.utcnow().isoformat(),
         "note": "USDT proxy for Kraken USD pairs; completed months only", "symbols": prov}, indent=1))

def load(s, tf_min=1, since=None):
    d = pd.read_parquet(DATA / f"{s}_1m.parquet")
    if since: d = d[d.t >= since]
    if tf_min == 1: return d.reset_index(drop=True)
    d = d.assign(b=(d.t // (tf_min * 60)) * tf_min * 60)
    g = d.groupby("b").agg(o=("o", "first"), h=("h", "max"), l=("l", "min"), c=("c", "last"), v=("v", "sum"), n=("t", "count"))
    g = g[g.n == tf_min]                       # drop incomplete buckets (no invented bars)
    return g.drop(columns="n").rename_axis("t").reset_index()

if __name__ == "__main__": update(int(sys.argv[1]) if len(sys.argv) > 1 else 12)
