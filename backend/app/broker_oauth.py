"""Interactive owner-only Keychain setup; never pass secrets in shell arguments."""
import argparse
from getpass import getpass
from http.server import BaseHTTPRequestHandler, HTTPServer
import secrets
import sys
from time import monotonic
from urllib.parse import parse_qs, urlencode, urlsplit
import webbrowser

from app.broker import BrokerError, Keychain, Upstox


def callback_code(redirect_uri, response_uri, state):
    registered, received = map(urlsplit, (redirect_uri, response_uri))
    if (registered.scheme not in ('http', 'https') or not registered.netloc or registered.username
            or registered.query or registered.fragment or received.fragment
            or (registered.scheme, registered.netloc, registered.path)
            != (received.scheme, received.netloc, received.path)):
        raise ValueError('callback does not match the registered redirect URI')
    values = parse_qs(received.query, keep_blank_values=True)
    codes, states = values.get('code', []), values.get('state', [])
    if ('error' in values or len(states) != 1 or not states[0].isascii()
            or not secrets.compare_digest(states[0], state) or len(codes) != 1 or not codes[0]):
        raise ValueError('invalid or unauthorised OAuth callback')
    return codes[0]


LOOPBACK_REDIRECT = 'http://127.0.0.1:8013/oauth/callback'


def authorize_locally(client_id, exchange, *, open_browser=webbrowser.open, timeout=300):
    state = secrets.token_urlsafe(32)
    query = urlencode(dict(response_type='code', client_id=client_id,
                           redirect_uri=LOOPBACK_REDIRECT, state=state))
    result = []

    class Callback(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(2)

        def log_message(self, *args):
            # The request line contains the authorization code.
            pass

        def do_GET(self):
            if self.headers.get('Host') != '127.0.0.1:8013' or not self.path.startswith('/oauth/callback?'):
                self.finish_page(404, 'Not found.')
                return
            try:
                code = callback_code(LOOPBACK_REDIRECT, 'http://127.0.0.1:8013' + self.path, state)
            except ValueError:
                self.finish_page(400, 'Authorization was not accepted. See the local terminal.')
                return
            result.append(code)
            self.finish_page(200, 'Callback received. Check the local terminal for the exchange result.')

        def finish_page(self, status, text):
            self.send_response(status)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(f'<!doctype html><title>PaperTrade OAuth</title><p>{text}</p>'.encode())

    with HTTPServer(('127.0.0.1', 8013), Callback) as server:
        server.timeout = 1
        if not open_browser(f'{Upstox.ACCOUNT}/v2/login/authorization/dialog?{query}'):
            raise BrokerError('could_not_open_authorization_browser')
        deadline = monotonic() + timeout
        while not result and monotonic() < deadline:
            server.handle_request()
    if not result:
        raise BrokerError('oauth_callback_timeout')
    exchange(code=result[0], client_id=client_id, redirect_uri=LOOPBACK_REDIRECT)


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='command', required=True)
    store = sub.add_parser('store')
    store.add_argument('name', choices=('owner-password', 'sandbox-token', 'oauth-client-secret'))
    oauth = sub.add_parser('authorize')
    oauth.add_argument('client_id')
    oauth.add_argument('redirect_uri')
    sub.add_parser('connect')
    args = parser.parse_args()
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        parser.exit(1, 'Use an interactive local terminal for hidden input.\n')
    keychain = Keychain()
    try:
        if args.command == 'store':
            value = getpass('Secret: ')
            if args.name == 'owner-password' and (len(value) < 24 or not value.isascii()):
                raise ValueError('use a unique ASCII password of at least 24 characters')
            keychain.set(args.name, value)
        elif args.command == 'connect':
            print(f'Register this exact redirect with Upstox: {LOOPBACK_REDIRECT}')
            client_id = getpass('Upstox Algo app API key (hidden): ').strip()
            if not client_id or any(c.isspace() for c in client_id):
                raise ValueError('invalid API key')
            secret = getpass('Upstox Algo app API secret (hidden): ')
            keychain.set('oauth-client-secret', secret)
            keychain.set('oauth-client-id', client_id)
            authorize_locally(client_id, Upstox(keychain).exchange_code)
        else:
            state = secrets.token_urlsafe(32)
            query = urlencode(dict(response_type='code', client_id=args.client_id,
                                   redirect_uri=args.redirect_uri, state=state))
            print(f'Open in a browser: {Upstox.ACCOUNT}/v2/login/authorization/dialog?{query}')
            callback = getpass('Paste the complete callback URL (hidden): ')
            code = callback_code(args.redirect_uri, callback, state)
            Upstox(keychain).exchange_code(code=code, client_id=args.client_id, redirect_uri=args.redirect_uri)
        print('Stored in macOS Keychain.')
    except BrokerError as exc:
        parser.exit(1, f'{exc}\n')
    except (ValueError, OSError):
        parser.exit(1, 'Invalid setup input or local callback port unavailable. No order was sent.\n')
    except Exception:
        parser.exit(1, 'Local credential setup failed. Check Keychain access; no order was sent.\n')


if __name__ == '__main__':
    main()
