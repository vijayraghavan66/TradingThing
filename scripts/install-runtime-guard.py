#!/usr/bin/env python3
"""Install the PaperTrade idle-sleep guard as a user-login launchd service."""
import os
from pathlib import Path
import plistlib
import subprocess


def main():
    root = Path(__file__).resolve().parents[1]
    home = Path.home()
    state = home / 'Library/Application Support/PaperTrade/runtime'
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = home / 'Library/LaunchAgents/com.papertrading.runtime-guard.plist'
    if target.exists():
        raise SystemExit('Runtime guard already installed; inspect its configuration before replacing it.')
    config = plistlib.loads((root / 'launchd/com.papertrading.runtime-guard.plist').read_bytes())
    config['ProgramArguments'][0] = str(root / 'backend/.venv/bin/python')
    config['WorkingDirectory'] = str(root / 'backend')
    config['StandardOutPath'] = str(state / 'guard.log')
    config['StandardErrorPath'] = str(state / 'guard.err.log')
    target.write_bytes(plistlib.dumps(config))
    subprocess.run(['plutil', '-lint', str(target)], check=True)
    subprocess.run(['launchctl', 'bootstrap', f'gui/{os.getuid()}', str(target)], check=True)
    print('Installed RunAtLoad + KeepAlive user agent. Recovery after reboot requires user login.')


if __name__ == '__main__':
    main()
