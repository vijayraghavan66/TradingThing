"""Fixed Upstox destinations. This release deliberately ships no live order transport."""
from datetime import datetime, time, timedelta
from enum import Enum
import json
from zoneinfo import ZoneInfo

import httpx


class Mode(str, Enum):
    PAPER = 'paper'
    SANDBOX = 'sandbox'
    LIVE = 'live'


class BrokerError(Exception):
    def __init__(self, code, *, uncertain=False):
        super().__init__(code)
        self.uncertain = uncertain


class Keychain:
    SERVICE = 'TradingThing.PaperTrade2'
    NAMES = frozenset({'owner-password', 'sandbox-token', 'account-token', 'oauth-client-secret',
                       'oauth-client-id', 'account-session'})

    def __init__(self):
        # Select macOS explicitly; never fall back to a plaintext backend.
        from keyring.backends.macOS import Keyring
        self.backend = Keyring()

    def get(self, name):
        if name not in self.NAMES:
            raise ValueError('unknown credential type')
        return self.backend.get_password(self.SERVICE, name)

    def set(self, name, secret):
        if name not in self.NAMES or not secret:
            raise ValueError('invalid credential type or empty secret')
        self.backend.set_password(self.SERVICE, name, secret)


class Upstox:
    ACCOUNT = 'https://api.upstox.com'
    SANDBOX = 'https://api-sandbox.upstox.com'
    READ = {
        'profile': '/v2/user/profile',
        'funds': '/v2/user/get-funds-and-margin',
        'cash': '/v3/user/get-funds-and-margin',
        'static_ips': '/v2/user/ip',
        'holdings': '/v2/portfolio/long-term-holdings',
        'positions': '/v2/portfolio/short-term-positions',
        'orders': '/v2/order/retrieve-all',
        'trades': '/v2/order/trades/get-trades-for-day',
    }
    WRITE = {
        'place': ('POST', '/v3/order/place'),
        'modify': ('PUT', '/v3/order/modify'),
        'cancel': ('DELETE', '/v3/order/cancel'),
    }

    def __init__(self, credentials, *, transport=None):
        self.credentials = credentials
        self.transport = transport

    def _request(self, method, url, *, token=None, mutation=False, api_version=None, **kwargs):
        headers = {'Accept': 'application/json'}
        if api_version:
            headers['Api-Version'] = api_version
        if token:
            headers['Authorization'] = f'Bearer {token}'
        try:
            with httpx.Client(trust_env=False, follow_redirects=False, timeout=8,
                              transport=self.transport) as client:
                response = client.request(method, url, headers=headers, **kwargs)
        except httpx.HTTPError:
            raise BrokerError('broker_transport_failure', uncertain=mutation) from None
        if response.status_code in (401, 403):
            raise BrokerError('credential_expired_or_denied')
        # Ambiguous HTTP responses are not proof that no mutation occurred.
        try:
            body = response.json()
        except ValueError:
            raise BrokerError('invalid_broker_response', uncertain=mutation) from None
        if not isinstance(body, dict):
            raise BrokerError('invalid_broker_response', uncertain=mutation)
        if response.status_code in (400, 422) and body.get('status') == 'error':
            raise BrokerError('broker_rejected')
        if not response.is_success or body.get('status') != 'success' or 'data' not in body:
            raise BrokerError('unconfirmed_broker_response', uncertain=mutation)
        return body['data']

    def account_status(self):
        token, expires = self._account_session()
        return {'configured': bool(token), 'scheduled_expiry': expires.isoformat() if expires else None,
                'reauthorization_due': bool(expires and datetime.now(expires.tzinfo) >= expires)}

    def _account_session(self):
        raw = self.credentials.get('account-session')
        if not raw:
            return self.credentials.get('account-token'), None  # legacy read-only credential
        try:
            data = json.loads(raw)
            expiry = datetime.fromisoformat(data['expires_at'])
            token = data['token']
            if expiry.utcoffset() is None or not isinstance(token, str) or not token:
                raise ValueError
            return token, expiry
        except (KeyError, TypeError, ValueError):
            raise BrokerError('invalid_account_session') from None

    def read_account(self, view):
        if view not in self.READ:
            raise BrokerError('unsupported_account_view')
        token, expiry = self._account_session()
        if not token:
            raise BrokerError('account_not_connected')
        if expiry and datetime.now(expiry.tzinfo) >= expiry:
            raise BrokerError('credential_expired_or_denied')
        return self._request('GET', self.ACCOUNT + self.READ[view], token=token,
                             api_version='3.0' if view == 'cash' else None)

    def sandbox_write(self, action, payload):
        if action not in self.WRITE:
            raise BrokerError('unsupported_sandbox_action')
        token = self.credentials.get('sandbox-token')
        if not token:
            raise BrokerError('sandbox_not_connected')
        method, path = self.WRITE[action]
        kwargs = {'params': payload} if action == 'cancel' else {'json': payload}
        data = self._request(method, self.SANDBOX + path, token=token, mutation=True, **kwargs)
        if not isinstance(data, dict):
            raise BrokerError('invalid_broker_acknowledgement', uncertain=True)
        ids = data.get('order_ids') or ([data['order_id']] if data.get('order_id') else [])
        if (not isinstance(ids, list) or not ids or
                any(not isinstance(i, str) or not i.isascii() or not i.isalnum() or len(i) > 64 for i in ids)):
            raise BrokerError('invalid_broker_acknowledgement', uncertain=True)
        return ids

    def exchange_code(self, *, code, client_id, redirect_uri):
        secret = self.credentials.get('oauth-client-secret')
        if not secret:
            raise BrokerError('oauth_client_secret_missing')
        # OAuth token endpoint returns a flat document, not the broker envelope.
        try:
            with httpx.Client(trust_env=False, follow_redirects=False, timeout=8,
                              transport=self.transport) as client:
                response = client.post(self.ACCOUNT + '/v2/login/authorization/token', data={
                    'code': code, 'client_id': client_id, 'client_secret': secret,
                    'redirect_uri': redirect_uri, 'grant_type': 'authorization_code',
                })
                response.raise_for_status()
                token = response.json()['access_token']
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            raise BrokerError('oauth_exchange_failed') from None
        if not isinstance(token, str) or not token or any(c.isspace() for c in token):
            raise BrokerError('oauth_exchange_failed')
        self.credentials.set('account-session', json.dumps({
            'token': token, 'expires_at': upstox_expiry(datetime.now(ZoneInfo('Asia/Kolkata'))).isoformat(),
        }))


def upstox_expiry(issued_at):
    ist = issued_at.astimezone(ZoneInfo('Asia/Kolkata'))
    cutoff = datetime.combine(ist.date(), time(3, 30), tzinfo=ist.tzinfo)
    return cutoff if ist < cutoff else cutoff + timedelta(days=1)
