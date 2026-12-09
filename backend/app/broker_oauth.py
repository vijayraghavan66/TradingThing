"""Interactive owner-only Keychain setup; never pass secrets in shell arguments."""
import argparse
from getpass import getpass
import secrets
from urllib.parse import parse_qs, urlencode, urlsplit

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


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='command', required=True)
    store = sub.add_parser('store')
    store.add_argument('name', choices=sorted(Keychain.NAMES - {'account-token'}))
    oauth = sub.add_parser('authorize')
    oauth.add_argument('client_id')
    oauth.add_argument('redirect_uri')
    args = parser.parse_args()
    keychain = Keychain()
    try:
        if args.command == 'store':
            value = getpass('Secret: ')
            if args.name == 'owner-password' and (len(value) < 24 or not value.isascii()):
                raise ValueError('use a unique ASCII password of at least 24 characters')
            keychain.set(args.name, value)
        else:
            state = secrets.token_urlsafe(32)
            query = urlencode(dict(response_type='code', client_id=args.client_id,
                                   redirect_uri=args.redirect_uri, state=state))
            print(f'Open in a browser: {Upstox.ACCOUNT}/v2/login/authorization/dialog?{query}')
            callback = getpass('Paste the complete callback URL (hidden): ')
            code = callback_code(args.redirect_uri, callback, state)
            Upstox(keychain).exchange_code(code=code, client_id=args.client_id, redirect_uri=args.redirect_uri)
        print('Stored in macOS Keychain.')
    except (ValueError, BrokerError) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
