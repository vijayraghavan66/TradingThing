"""Secure macOS Keychain integration for Upstox Analytics Token.

Only the read-only Analytics Token is stored — no API key or secret.
The token is never logged, exposed in URLs, or written to disk.
"""

import keyring
import os
from typing import Optional
from app.core.logging import get_logger

logger = get_logger(__name__)

SERVICE_NAME = "paper_trading_upstox"
USERNAME_ANALYTICS_TOKEN = "upstox_analytics_token"


def _sanitize_for_log(value: Optional[str]) -> str:
    """Return a safe representation of a token for logging."""
    if not value:
        return "<not set>"
    if len(value) <= 8:
        return "*" * len(value)
    return value[:4] + "…" + value[-4:]


def set_analytics_token(token: str) -> bool:
    """Store the Upstox Analytics Token in macOS Keychain.

    Args:
        token: The read-only Analytics Token from Upstox Console.

    Returns:
        True on success.
    """
    if not token or not token.strip():
        logger.error("Refusing to store empty analytics token")
        return False
    try:
        keyring.set_password(SERVICE_NAME, USERNAME_ANALYTICS_TOKEN, token.strip())
        logger.info("Analytics token stored in macOS Keychain (%s)", _sanitize_for_log(token))
        return True
    except Exception as e:
        logger.error("Failed to store analytics token in Keychain: %s", e)
        return False


def get_analytics_token() -> Optional[str]:
    """Retrieve the Upstox Analytics Token from macOS Keychain.

    Returns:
        The token string, or None if not found.
    """
    try:
        token = keyring.get_password(SERVICE_NAME, USERNAME_ANALYTICS_TOKEN)
        if token:
            logger.debug("Analytics token retrieved from Keychain (%s)", _sanitize_for_log(token))
            return token
        logger.debug("No analytics token found in Keychain")
        return None
    except Exception as e:
        logger.error("Failed to retrieve analytics token from Keychain: %s", e)
        return None


def delete_analytics_token() -> bool:
    """Delete the stored Analytics Token from macOS Keychain."""
    try:
        keyring.delete_password(SERVICE_NAME, USERNAME_ANALYTICS_TOKEN)
        logger.info("Analytics token deleted from Keychain")
        return True
    except keyring.errors.PasswordDeleteError:
        logger.info("No analytics token to delete")
        return True
    except Exception as e:
        logger.error("Failed to delete analytics token: %s", e)
        return False


def check_keychain_available() -> bool:
    """Return True if macOS Keychain is accessible."""
    try:
        backend = keyring.get_keyring()
        logger.debug("Keyring backend: %s", backend)
        return True
    except Exception as e:
        logger.warning("Keychain not available: %s", e)
        return False


# ---- Backwards-compatibility aliases (no-op for old API) ----

def set_upstox_credentials(api_key: str = "", api_secret: str = "", access_token: str = "") -> bool:
    """Legacy wrapper — stores only the access_token as the Analytics Token."""
    return set_analytics_token(access_token)


def get_upstox_credentials() -> tuple:
    """Legacy wrapper — returns (None, None, analytics_token)."""
    token = get_analytics_token()
    return (None, None, token)


def delete_upstox_credentials() -> bool:
    """Legacy wrapper — deletes the analytics token."""
    return delete_analytics_token()


def create_cli_token_entry() -> None:
    """Interactive CLI prompt to enter the Upstox Analytics Token."""
    import getpass

    print("=" * 60)
    print("  UPSTOX ANALYTICS TOKEN SETUP")
    print("=" * 60)
    print()
    print("Enter your read-only Analytics Token from the Upstox Developer Console:")
    print("  https://console.upstox.com/  →  My Apps  →  Analytics Token")
    print()
    print("Only the Analytics Token is required — no API key or secret.")
    print("The token grants read-only market-data access and cannot place orders.")
    print()
    print("=" * 60)
    print()

    token = getpass.getpass("Analytics Token: ").strip()

    if not token:
        print("\n❌ No token entered. Aborting.")
        return

    if set_analytics_token(token):
        print("\n✅ Analytics Token stored securely in macOS Keychain.")
        print("   You can now start the server and use live market data.")
        print("   To remove:  python -m app.cli delete")
    else:
        print("\n❌ Failed to store token. Is keyring installed?")
        print("   pip install keyring")


if __name__ == "__main__":
    create_cli_token_entry()
