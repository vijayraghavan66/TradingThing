"""Separate localhost control plane. No legacy portfolio database is opened."""
import os
from pathlib import Path
import secrets
from datetime import datetime, timezone
from functools import lru_cache
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.broker import BrokerError, Keychain, Mode, Upstox
from app.broker_gateway import Change, Gateway, Modify, Order

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost'])
security = HTTPBasic(auto_error=False)


@lru_cache(maxsize=1)
def gateway():
    os.umask(0o077)
    state = Path.home() / 'Library' / 'Application Support' / 'PaperTrade2'
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    if state.is_symlink() or state.stat().st_mode & 0o077:
        raise RuntimeError('broker state directory is not private')
    ledger = state / 'sandbox.sqlite3'
    if ledger.is_symlink() or (ledger.exists() and ledger.stat().st_mode & 0o077):
        raise RuntimeError('sandbox ledger is not private')
    return Gateway(ledger, Upstox(Keychain()))


def owner(request: Request, credentials: HTTPBasicCredentials | None = Depends(security)):
    if not request.client or request.client.host not in ('127.0.0.1', '::1'):
        raise HTTPException(403, 'loopback only')
    if credentials and credentials.username == 'owner':
        try:
            expected = gateway().broker.credentials.get('owner-password')
        except Exception:
            raise HTTPException(503, 'owner authentication unavailable') from None
        if expected and secrets.compare_digest(credentials.password.encode(), expected.encode()):
            return
    raise HTTPException(401, 'owner authentication required', headers={'WWW-Authenticate': 'Basic realm="PaperTrade2"'})


def local_write(request: Request, marker: str | None = Header(default=None, alias='X-PaperTrade-Action')):
    origin = request.headers.get('origin')
    if marker != 'sandbox' or (origin and origin != 'http://' + request.headers['host']):
        raise HTTPException(403, 'same-origin sandbox request required')


@app.middleware('http')
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Content-Security-Policy'] = "default-src 'none'; script-src 'self'; connect-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'"
    return response


@app.get('/health')
def health():
    return {'service': 'papertrade2-broker-preview', 'default_mode': 'paper', 'live_mutations': False}


@app.get('/', response_class=HTMLResponse, dependencies=[Depends(owner)])
def dashboard():
    return Path(__file__).with_name('broker_dashboard.html').read_text(encoding='utf-8')


@app.get('/dashboard.js', dependencies=[Depends(owner)])
def javascript():
    return Response(Path(__file__).with_name('broker_dashboard.js').read_text(encoding='utf-8'), media_type='text/javascript')


@app.get('/api/account/{view}', dependencies=[Depends(owner)])
def account(view: Literal['profile', 'funds', 'holdings', 'positions', 'orders', 'trades']):
    try:
        return {'mode': 'live', 'read_only': True, 'synced_at': datetime.now(timezone.utc).isoformat(),
                'data': gateway().broker.read_account(view)}
    except BrokerError as exc:
        raise HTTPException(503, str(exc)) from None


@app.post('/api/sandbox/pause', dependencies=[Depends(owner), Depends(local_write)])
def pause():
    gateway().pause_file.touch(mode=0o600, exist_ok=True)
    return {'paused': True, 'cancellation_available': True}


@app.get('/api/sandbox/audit', dependencies=[Depends(owner)])
def audit():
    return gateway().history()


def dispatch(mode, action, request_id, order):
    try:
        return gateway().execute(mode, action, request_id, order)
    except BrokerError as exc:
        raise HTTPException(403 if mode is Mode.LIVE else 409, str(exc)) from None


@app.post('/api/{mode}/place', dependencies=[Depends(owner), Depends(local_write)])
def place(mode: Mode, order: Order, key: str = Header(alias='Idempotency-Key')):
    return dispatch(mode, 'place', key, order)


@app.post('/api/{mode}/modify', dependencies=[Depends(owner), Depends(local_write)])
def modify(mode: Mode, order: Modify, key: str = Header(alias='Idempotency-Key')):
    return dispatch(mode, 'modify', key, order)


@app.post('/api/{mode}/cancel', dependencies=[Depends(owner), Depends(local_write)])
def cancel(mode: Mode, order: Change, key: str = Header(alias='Idempotency-Key')):
    return dispatch(mode, 'cancel', key, order)
