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
        for n, m, c in (("shadow-crypto-det", "crypto", "1000"), ("shadow-nse-det", "nse", "100000")):
            _book.create(n, m, c)
            for strategy in ('momentum', 'mean_reversion', 'breakout', 'ema_rsi'):
                candidate = f'shadow-{m}-{strategy}'
                _book.create(candidate, m, c)
                with _book.lock:
                    _book.db.execute('insert or ignore into shadow_config values(?,?,?,1)', (candidate, 'scalping', strategy))
    return _book

@router.get("/profiles")
async def profiles(): return {"profiles": PROFILES, "round_trip_cost": {"crypto": round_trip_cost("crypto"), "nse": round_trip_cost("nse")}}

@router.get('/learning')
async def learning_status():
    from app.intel.learning import state
    return await asyncio.to_thread(state)


@router.get("/models")
async def models():
    from app.intel.marketwide import scanner
    status = 'experimental-paper-enabled' if scanner.model_entries else 'experimental-paper-disabled'
    return {"models": [
        {"name": "deterministic", "status": "experimental", "note": "unvalidated forward"},
        {"name": "lightgbm", "status": status, "note": "Isolated Kraken forward experiment; no operational promotion"},
        {"name": "catboost", "status": status, "note": "Isolated Kraken forward experiment; no operational promotion"},
        {"name": "kronos-mlx", "status": status, "note": "Fixed Kronos Mini, BTC/USD hourly; requires cached MLX runtime"}]}

@router.get("/shadow")
async def shadow(): 
    return await asyncio.to_thread(snapshot)

@router.post("/shadow/{name}/promote-request")
async def promote_req(name: str):
    s = book().summary(name, {})
    return book().request_promotion(name, {"trades": s["trades"], "profit_factor": s["profit_factor"], "net_pnl": s["net_pnl"]})

@router.post("/shadow/{name}/promote")
async def promote(name: str, confirm: bool = False): return book().promote(name, confirm)


# Lifetime is owned by the FastAPI scheduler lifecycle, not by a browser.
import asyncio
from typing import Literal
from pydantic import BaseModel
from app.core.logging import get_logger
from app.intel.runner import ShadowRunner

logger = get_logger(__name__)
_runners = {}
_tasks = []


async def _maintain_kraken(client, symbols):
    while True:
        if not client.ws_connected and not (client._ws_task and not client._ws_task.done()):
            try:
                await client.connect_websocket(symbols)
            except Exception:
                logger.exception('Unable to establish Kraken shadow feed')
        await asyncio.sleep(30)


async def start_shadow():
    from app.data.kraken_provider import DISPLAY_SYMBOLS, kraken_client
    from app.data.market_stream import crypto_stream, nse_stream
    from app.engine.auto_trader import SCAN_SYMBOLS
    from app.main import ensure_nse_poller
    from app.intel.marketwide import scanner
    for market, stream, symbols in (('crypto', crypto_stream, DISPLAY_SYMBOLS), ('nse', nse_stream, SCAN_SYMBOLS)):
        runner = ShadowRunner(book(), market, stream, symbols)
        _runners[market] = runner
        _tasks.append(asyncio.create_task(runner.run()))
    ensure_nse_poller(SCAN_SYMBOLS)
    _tasks.append(asyncio.create_task(_maintain_kraken(kraken_client, DISPLAY_SYMBOLS)))
    _tasks.extend(scanner.start(book()))


@router.get('/model-paper')
async def model_paper_status(after: int | None = None):
    from app.intel.marketwide import scanner
    if scanner.model_paper is None:
        return {'paper_only': True, 'entries_enabled': False, 'state': 'not_initialized'}
    result = await asyncio.to_thread(scanner.model_paper.report, scanner.model_quotes(), time.time(), after)
    return dict(result, entries_enabled=scanner.model_entries)


@router.get('/marketwide/decisions/{market}')
async def marketwide_decisions(market: Literal['nse', 'crypto']):
    return await asyncio.to_thread(book().decisions, f'marketwide-scan-{market}-v2')


@router.get('/marketwide')
async def marketwide_status():
    from app.intel.marketwide import scanner
    from app.engine.scheduler import scheduler
    status = await asyncio.to_thread(scanner.status)
    from app.engine.crypto_auto_trader import crypto_auto_trader
    status['nse']['operational_decisions'] = dict(scheduler.trader.decisions)
    status['crypto']['operational_decisions'] = dict(crypto_auto_trader.decisions)
    return status


async def stop_shadow():
    for task in _tasks:
        task.cancel()
    await asyncio.gather(*_tasks, return_exceptions=True)
    _tasks.clear()
    _runners.clear()


class ShadowConfig(BaseModel):
    profile: Literal['scalping', 'intraday', 'swing']
    strategy: Literal['momentum', 'mean_reversion', 'breakout', 'ema_rsi']
    enabled: bool


@router.put('/shadow/{name}/config')
async def configure_shadow(name: str, config: ShadowConfig):
    if name.startswith('marketwide-'):
        raise HTTPException(409, 'Market-wide challengers use versioned configurations')
    try:
        await asyncio.to_thread(book().configure, name, config.profile, config.strategy, config.enabled)
    except KeyError:
        raise HTTPException(404, 'Unknown experimental portfolio')
    return config


def snapshot():
    from app.intel.marketwide import PROFILE, scanner

    b = book()
    rows = []
    now = time.time()
    broad_status = scanner.status()
    for market in ('nse', 'crypto'):
        runner = _runners.get(market)
        broad_marks = scanner.fresh_marks(market, now)
        legacy_marks = dict(runner.marks) if runner else {}
        for name, profile, strategy, enabled in b.configurations(market):
            broad = name.startswith('marketwide-')
            marks = broad_marks if broad else legacy_marks
            prices = {s: v[0] for s, v in marks.items()}
            with b.lock:
                positions = b.open_positions(name)
                stale = [s for s in positions if s not in marks or not -2 <= now - marks[s][1] <= 60]
                summary = b.summary(name, prices)
                rows.append(dict(summary, profile=PROFILE if broad else profile,
                                 strategy=name.rsplit('-', 1)[-1] if broad else strategy,
                                 enabled=broad_status[market]['experimental_execution'] if broad else bool(enabled),
                                 accepted_events=(broad_status[market]['totals'].get('accepted', 0) if broad else runner.events if runner else 0),
                                 stale_positions=stale, valuation_status='estimated' if stale else 'observed',
                                 decisions=b.decisions(name), fills=b.fills(name)))
    return rows
