#!/usr/bin/env bash
# =============================================================================
# publish.sh — export approved source files into the clean GitHub clone,
#              scan for secrets, show the diff, commit, and push.
#
# Usage:
#   ./scripts/publish.sh          full sync + commit + push
#   ./scripts/publish.sh --dry    sync + diff (no commit / push)
#   ./scripts/publish.sh --diff   sync + diff only (no commit / push)
# =============================================================================
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CLONE_DIR="$HOME/Projects/TradingThing"

DRY=false
DIFF_ONLY=false
BRANCH=main
for arg in "$@"; do
  case "$arg" in
    --dry) DRY=true ;;
    --diff) DIFF_ONLY=true ;;
    --marketwide) BRANCH=feature/market-wide-paper-research ;;
    *) echo "Unknown publish option: $arg" >&2; exit 2 ;;
  esac
done

# --- guards ------------------------------------------------------------------
if [ ! -d "$ROOT_DIR/backend/app" ]; then
  echo "[ERROR] Run from inside PaperTradingWebapp." >&2; exit 1
fi
if [ ! -d "$CLONE_DIR/.git" ]; then
  echo "[ERROR] Clone not found: $CLONE_DIR" >&2; exit 1
fi

# Work in a disposable clone. Never clean the permanent mirror or operational repo.
WORK=$(mktemp -d "${TMPDIR:-/tmp}/papertrade-publish.XXXXXXXX")
trap 'rm -rf "$WORK"' EXIT
EXPECTED=https://github.com/vijayraghavan66/TradingThing.git
[ "$(git -C "$CLONE_DIR" remote get-url origin)" = "$EXPECTED" ] || exit 1
[ -z "$(git -C "$CLONE_DIR" status --porcelain)" ] || { echo 'Publishing mirror is dirty' >&2; exit 1; }
git clone -q --single-branch -b "$BRANCH" "$EXPECTED" "$WORK/repo"
cd "$WORK/repo"
git rm -qr .

# Export only tracked source paths that match narrow path/type policies.
while IFS= read -r -d '' rel; do
  case "$rel" in
    README.md|RECOVERY_CHECKLIST.md|.gitignore|start.sh|scripts/manage.sh|scripts/publish.sh|launchd/com.papertrading.*.plist|backend/.env.example|backend/README.md|backend/MARKETWIDE.md|backend/requirements.txt|backend/pyproject.toml|backend/start_server.py|backend/app/*.py|backend/tests/*.py|frontend/.env.local.example|frontend/README.md|frontend/package.json|frontend/package-lock.json|frontend/next-env.d.ts|frontend/tsconfig.json|frontend/*config.js|frontend/jest.setup.js|frontend/src/*.ts|frontend/src/*.tsx|frontend/src/*.css|ml/*.py|ml/.gitignore)
      src="$ROOT_DIR/$rel"
      [ -f "$src" ] || continue
      [ ! -L "$src" ] || { echo "Symlink rejected: $rel" >&2; exit 2; }
      mkdir -p "$(dirname "$rel")"
      case "$rel" in
        launchd/*.plist|start.sh)
          sed -E 's|/Users/[^/<>"[:space:]]+/Projects/PaperTradingWebapp|/path/to/PaperTradingWebapp|g' "$src" > "$rel"
          [ ! -x "$src" ] || chmod +x "$rel" ;;
        *) cp -p "$src" "$rel" ;;
      esac ;;
  esac
done < <(git -C "$ROOT_DIR" ls-files -z)
for required in backend/app/main.py frontend/src/lib/api.ts frontend/src/lib/utils.ts frontend/src/lib/candles.ts; do
  [ -f "$required" ] || { echo "Missing required source: $required" >&2; exit 2; }
done

# --- secret scan --------------------------------------------------------------
echo "=== Secret scan ==="
SECRETS=0
PATTERNS=(
  'eyJ[a-zA-Z0-9_-]{20,}\.[a-zA-Z0-9_-]{20,}\.[a-zA-Z0-9_-]{20,}'
  'ghp_[a-zA-Z0-9]{36}'
  'gho_[a-zA-Z0-9]{36}'
  'sk-[a-zA-Z0-9]{32,}'
  'api[_-]?key\s*[=:]\s*["'"'"'][a-zA-Z0-9_-]{10,}'
  'api[_-]?secret\s*[=:]\s*["'"'"'][a-zA-Z0-9_-]{10,}'
)
while IFS= read -r -d '' f; do
  for pat in "${PATTERNS[@]}"; do
    if grep -qE "$pat" "$f" 2>/dev/null; then
      echo "[SECRET] $f — matches: $pat" >&2
      SECRETS=$((SECRETS + 1))
    fi
  done
done < <(find . -type f -not -path './.git/*' -print0)

# Forbidden file patterns
for fb in paper_trading.db portfolio.db crypto_portfolio.db .env .scheduler_state.json credentials.json '*.bak' '*.sqlite' '*.sqlite3' '*.backup' 'daily-20*.json'; do
  hits=$(find . -maxdepth 5 -name "$fb" -not -path './.git/*' 2>/dev/null || true)
  if [ -n "$hits" ]; then
    echo "[SECRET] Prohibited file: $fb" >&2; echo "$hits" >&2
    SECRETS=$((SECRETS + 1))
  fi
done

if [ "$SECRETS" -gt 0 ]; then
  echo "[FAIL] $SECRETS secret(s) found. Aborting." >&2; exit 2
fi
echo "[OK] Clean."

# --- diff --------------------------------------------------------------------
echo "=== Diff ==="
git add -f -A .
git diff --cached --stat
git diff --cached --shortstat

if "$DIFF_ONLY" || "$DRY"; then
  echo "[OK] Diff ready (no commit or push)."
  exit 0
fi

# --- commit ------------------------------------------------------------------
COMMIT_MSG="sync: PaperTradingWebapp source ($(date -u +%Y-%m-%dT%H:%MZ))"
if git diff --cached --quiet; then
  echo "No source changes."
  exit 0
fi
git commit -m "$COMMIT_MSG"

# --- push --------------------------------------------------------------------
echo "=== Pushing ==="
git push origin "HEAD:refs/heads/$BRANCH"
if [ "$BRANCH" = main ]; then
  git -C "$CLONE_DIR" pull --ff-only origin main
fi
[ "$(git ls-remote origin "refs/heads/$BRANCH" | cut -f1)" = "$(git rev-parse HEAD)" ]
echo "=== Done ==="
echo "Remote SHA: $(git rev-parse HEAD)"
echo "URL:        https://github.com/vijayraghavan66/TradingThing"
