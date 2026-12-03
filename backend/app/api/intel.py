"""Read/experiment endpoints. Uses isolated shadow.db; no operational writes."""
import os, time
from decimal import Decimal as D
from fastapi import APIRouter, HTTPException
from app.intel.signal import evaluate, PROFILES, round_trip_cost
from app.intel.shadow import ShadowBook

router = APIRouter()
_book = None
def book():
    global _book
    if _book is None:
        _book = ShadowBook(os.environ.get("SHADOW_DB", os.path.join(os.path.dirname(__file__), "..", "..", "shadow.db")))
        for n, m, c in (("shadow-crypto-det", "crypto", "1000"), ("shadow-nse-det", "nse", "100000")): _book.create(n, m, c)
    return _book

@router.get("/profiles")
async def profiles(): return {"profiles": PROFILES, "round_trip_cost": {"crypto": round_trip_cost("crypto"), "nse": round_trip_cost("nse")}}

@router.get("/models")
async def models():
    return {"models": [
        {"name": "deterministic", "status": "experimental", "note": "unvalidated forward"},
        {"name": "lightgbm", "status": "experimental-not-deployed", "note": "no net edge in walk-forward (ml/research.py)", "infer_ms_p50": 0.2},
        {"name": "catboost", "status": "experimental-not-deployed", "note": "no net edge in walk-forward"},
        {"name": "kronos-mlx", "status": "not-evaluated", "note": "not benchmarked"}]}

@router.get("/shadow")
async def shadow(): 
    b = book(); return [b.summary(n[0], {}) for n in b.db.execute("select name from portfolios")]

@router.post("/shadow/{name}/promote-request")
async def promote_req(name: str):
    s = book().summary(name, {})
    return book().request_promotion(name, {"trades": s["trades"], "profit_factor": s["profit_factor"], "net_pnl": s["net_pnl"]})

@router.post("/shadow/{name}/promote")
async def promote(name: str, confirm: bool = False): return book().promote(name, confirm)
