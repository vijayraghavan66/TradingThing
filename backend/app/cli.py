"""CLI tools for Analytics Token management."""

import sys
from app.core.keychain import (
    create_cli_token_entry,
    get_analytics_token,
    delete_analytics_token,
    check_keychain_available,
)


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python -m app.cli <command>")
        print()
        print("Commands:")
        print("  set       Enter Upstox Analytics Token securely (hidden input)")
        print("  check     Check if a token is stored in Keychain")
        print("  delete    Remove the stored token")
        print("  status    Show Keychain availability and token status")
        sys.exit(1)

    command = sys.argv[1].lower()

    if command == "set":
        create_cli_token_entry()

    elif command == "check":
        token = get_analytics_token()
        if token:
            print("✅ Analytics Token found in Keychain")
            print(f"   Token: {token[:4]}…{token[-4:]}")
        else:
            print("❌ No Analytics Token in Keychain")
            print("   Run:  python -m app.cli set")

    elif command == "delete":
        confirm = input("Delete the stored Analytics Token? (yes/no): ").strip().lower()
        if confirm == "yes":
            ok = delete_analytics_token()
            print("✅ Deleted." if ok else "❌ Delete failed.")
        else:
            print("Cancelled.")

    elif command == "status":
        print("=" * 60)
        print("  SYSTEM STATUS")
        print("=" * 60)
        if check_keychain_available():
            print("✅ macOS Keychain:  Available")
        else:
            print("❌ macOS Keychain:  Unavailable (pip install keyring)")

        token = get_analytics_token()
        if token:
            print(f"✅ Analytics Token:  {token[:4]}…{token[-4:]}")
        else:
            print("❌ Analytics Token:  Not configured")
            print("   Run:  python -m app.cli set")
        print("=" * 60)

    else:
        print(f"Unknown command: {command}")
        sys.exit(1)


if __name__ == "__main__":
    main()
