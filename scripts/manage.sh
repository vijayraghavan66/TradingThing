#!/usr/bin/env bash
# ============================================================================
# PaperTradingWebapp — Service Manager
# ============================================================================
# start | stop | restart | status | logs | backup
#
# Controls the backend, frontend (production build), and Ollama.
# All services bind to 127.0.0.1 / localhost only.
#
# Usage:  ./scripts/manage.sh <command>
# ============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
BACKEND_DIR="$PROJECT_DIR/backend"
FRONTEND_DIR="$PROJECT_DIR/frontend"
LOG_DIR="$PROJECT_DIR/logs"
BAK_DIR="$PROJECT_DIR/backups"
PID_DIR="$PROJECT_DIR/.pids"

BACKEND_PORT=8001
FRONTEND_PORT=3000
OLLAMA_PORT=11434

mkdir -p "$LOG_DIR" "$BAK_DIR" "$PID_DIR"

# ---- helper functions -----------------------------------------------------

_is_running() {
    local pidfile="$1"
    if [ -f "$pidfile" ]; then
        local pid
        pid=$(cat "$pidfile")
        if kill -0 "$pid" 2>/dev/null; then
            return 0
        fi
    fi
    return 1
}

_wait_for_port() {
    local port="$1" max_wait="${2:-30}" elapsed=0
    while [ $elapsed -lt $max_wait ]; do
        if lsof -iTCP:"$port" -sTCP:LISTEN -P -n 2>/dev/null | grep -q LISTEN; then
            return 0
        fi
        sleep 1
        elapsed=$((elapsed + 1))
    done
    return 1
}

_backend_env() {
    # Ollama runs on localhost, no system proxy
    export NO_PROXY="localhost,127.0.0.1,::1"
    export no_proxy="localhost,127.0.0.1,::1"
}

_ollama_running() {
    curl -sf --noproxy '*' "http://127.0.0.1:11434/api/tags" >/dev/null 2>&1
}

# ---- commands --------------------------------------------------------------

cmd_start() {
    echo "=== PaperTradingWebapp — Starting all services ==="

    # --- Ollama ---
    if _ollama_running; then
        echo "✅ Ollama already running on 127.0.0.1:$OLLAMA_PORT"
        # Track the actual running PID
        local _opid
        _opid=$(lsof -iTCP:"$OLLAMA_PORT" -sTCP:LISTEN -t 2>/dev/null | head -1)
        [ -n "$_opid" ] && echo "$_opid" > "$PID_DIR/ollama.pid"
    else
        echo "Starting Ollama…"
        OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NOHISTORY=1 \
            ollama serve &>/dev/null &
        local opid=$!
        echo "$opid" > "$PID_DIR/ollama.pid"
        sleep 2
        if _ollama_running; then
            echo "✅ Ollama started (pid $opid)"
        else
            echo "⚠️  Ollama may not be running — continuing"
        fi
    fi

    # Warm the AI model
    if _ollama_running; then
        curl -sf --noproxy '*' -X POST "http://127.0.0.1:11434/api/generate" \
            -d '{"model":"llama3.2:3b","prompt":"Ping","options":{"num_predict":3},"keep_alive":-1}' \
            >/dev/null 2>&1 || true
        echo "✅ AI model warmed (llama3.2:3b)"
    fi

    # --- Backend ---
    if _is_running "$PID_DIR/backend.pid"; then
        echo "✅ Backend already running on 127.0.0.1:$BACKEND_PORT"
    else
        echo "Starting backend (uvicorn)…"
        _backend_env
        cd "$BACKEND_DIR"
        .venv/bin/python -m uvicorn app.main:app \
            --host 127.0.0.1 \
            --port "$BACKEND_PORT" \
            --log-level info \
            &>"$LOG_DIR/backend.log" &
        local bpid=$!
        echo "$bpid" > "$PID_DIR/backend.pid"
        if _wait_for_port "$BACKEND_PORT" 20; then
            echo "✅ Backend started (pid $bpid, 127.0.0.1:$BACKEND_PORT)"
        else
            echo "❌ Backend failed to start — see $LOG_DIR/backend.log"
        fi
    fi

    # --- Frontend (production build) ---
    if _is_running "$PID_DIR/frontend.pid"; then
        echo "✅ Frontend already running on localhost:$FRONTEND_PORT"
    else
        cd "$FRONTEND_DIR"
        if [ ! -d ".next" ]; then
            echo "Building production frontend (one-time)…"
            npm run build &>"$LOG_DIR/frontend-build.log" || {
                echo "❌ Frontend build failed — see $LOG_DIR/frontend-build.log"
                return 1
            }
        fi
        echo "Starting frontend (next start)…"
        npm run start -- --port "$FRONTEND_PORT" &>"$LOG_DIR/frontend.log" &
        local fpid=$!
        echo "$fpid" > "$PID_DIR/frontend.pid"
        if _wait_for_port "$FRONTEND_PORT" 20; then
            echo "✅ Frontend started (pid $fpid, localhost:$FRONTEND_PORT)"
        else
            echo "❌ Frontend failed to start — see $LOG_DIR/frontend.log"
        fi
    fi

    echo ""
    echo "=== All services up ==="
    cmd_status
}

cmd_stop() {
    echo "=== PaperTradingWebapp — Stopping all services ==="
    for svc in frontend backend ollama; do
        local pf="$PID_DIR/$svc.pid"
        if _is_running "$pf"; then
            local pid
            pid=$(cat "$pf")
            echo "Stopping $svc (pid $pid)…"
            kill "$pid" 2>/dev/null || true
            sleep 1
            kill -9 "$pid" 2>/dev/null || true
            rm -f "$pf"
            echo "✅ $svc stopped"
        else
            echo "  $svc not running"
        fi
    done
    echo "✅ All services stopped"
}

cmd_restart() {
    cmd_stop
    sleep 2
    cmd_start
}

cmd_status() {
    echo "=== PaperTradingWebapp — Status ==="
    local all_ok=true

    for svc in ollama backend frontend; do
        local pf="$PID_DIR/$svc.pid"
        if _is_running "$pf"; then
            local pid
            pid=$(cat "$pf")
            echo "✅ $svc  running (pid $pid)"
        else
            echo "❌ $svc  NOT running"
            all_ok=false
        fi
    done

    # Port check
    echo ""
    echo "Ports:"
    for port in $OLLAMA_PORT $BACKEND_PORT $FRONTEND_PORT; do
        if lsof -iTCP:"$port" -sTCP:LISTEN -P -n 2>/dev/null | grep -q LISTEN; then
            echo "  ✅ :$port LISTEN"
        else
            echo "  ❌ :$port — no listener"
            all_ok=false
        fi
    done

    # API check
    echo ""
    if curl -sf "http://127.0.0.1:$BACKEND_PORT/health" >/dev/null 2>&1; then
        local health
        health=$(curl -sf "http://127.0.0.1:$BACKEND_PORT/health")
        echo "  API health: $health"
    else
        echo "  API health: unreachable"
        all_ok=false
    fi

    if $all_ok; then
        echo ""
        echo "✅ All systems operational"
    fi
}

cmd_logs() {
    local svc="${1:-}"
    if [ "$svc" = "backend" ]; then
        tail -f "$LOG_DIR/backend.log"
    elif [ "$svc" = "frontend" ]; then
        tail -f "$LOG_DIR/frontend.log"
    elif [ "$svc" = "build" ]; then
        cat "$LOG_DIR/frontend-build.log"
    else
        echo "Usage: manage.sh logs <backend|frontend|build>"
        echo ""
        echo "Last 20 lines of each log:"
        echo "--- backend ---"
        tail -20 "$LOG_DIR/backend.log" 2>/dev/null || echo "(empty)"
        echo "--- frontend ---"
        tail -20 "$LOG_DIR/frontend.log" 2>/dev/null || echo "(empty)"
    fi
}

cmd_backup() {
    local ts
    ts=$(date +%Y%m%d_%H%M%S)
    echo "Backing up databases…"
    cp "$BACKEND_DIR/paper_trading.db" "$BAK_DIR/paper_trading.db.$ts.bak" 2>/dev/null || true
    echo "✅ Backup: $BAK_DIR/paper_trading.db.$ts.bak"

    # Rotate old backups — keep last 30
    local count
    count=$(ls -1 "$BAK_DIR"/paper_trading.db.*.bak 2>/dev/null | wc -l | tr -d ' ')
    if [ "$count" -gt 30 ]; then
        ls -1t "$BAK_DIR"/paper_trading.db.*.bak | tail -n +31 | xargs rm -f
        echo "  (rotated — kept 30 most recent)"
    fi
}

# ---- launchd integration ---------------------------------------------------

cmd_launchd_backend() {
    # Called by launchd — starts backend only, daemon-style
    _backend_env
    cd "$BACKEND_DIR"
    exec .venv/bin/python -m uvicorn app.main:app \
        --host 127.0.0.1 \
        --port "$BACKEND_PORT" \
        --log-level info
}

cmd_launchd_frontend() {
    # Called by launchd — starts frontend only, daemon-style
    cd "$FRONTEND_DIR"
    exec npm run start -- --port "$FRONTEND_PORT"
}

cmd_install_launchd() {
    echo "=== Installing launchd services ==="
    local launchd_dir="$HOME/Library/LaunchAgents"
    mkdir -p "$launchd_dir"

    cp "$PROJECT_DIR/launchd/com.papertrading.backend.plist" "$launchd_dir/"
    cp "$PROJECT_DIR/launchd/com.papertrading.frontend.plist" "$launchd_dir/"

    launchctl bootout "gui/$(id -u)/com.papertrading.backend" 2>/dev/null || true
    launchctl bootout "gui/$(id -u)/com.papertrading.frontend" 2>/dev/null || true

    launchctl bootstrap "gui/$(id -u)" "$launchd_dir/com.papertrading.backend.plist"
    launchctl bootstrap "gui/$(id -u)" "$launchd_dir/com.papertrading.frontend.plist"

    echo "✅ launchd services installed and started"
    echo "   Backend:  com.papertrading.backend"
    echo "   Frontend: com.papertrading.frontend"
    echo ""
    echo "To uninstall: $0 uninstall-launchd"
}

cmd_uninstall_launchd() {
    echo "=== Removing launchd services ==="
    launchctl bootout "gui/$(id -u)/com.papertrading.backend" 2>/dev/null || true
    launchctl bootout "gui/$(id -u)/com.papertrading.frontend" 2>/dev/null || true

    rm -f "$HOME/Library/LaunchAgents/com.papertrading.backend.plist"
    rm -f "$HOME/Library/LaunchAgents/com.papertrading.frontend.plist"

    echo "✅ launchd services removed"
}


# ---- dispatch --------------------------------------------------------------

case "${1:-}" in
    start)              cmd_start ;;
    stop)               cmd_stop ;;
    restart)            cmd_restart ;;
    status)             cmd_status ;;
    logs)               cmd_logs "${2:-}" ;;
    backup)             cmd_backup ;;
    launchd-backend)    cmd_launchd_backend ;;
    launchd-frontend)   cmd_launchd_frontend ;;
    install-launchd)    cmd_install_launchd ;;
    uninstall-launchd)  cmd_uninstall_launchd ;;
    *)
        echo "Usage: $0 {start|stop|restart|status|logs|backup|install-launchd|uninstall-launchd}"
        echo ""
        echo "  start             Start all services (Ollama, backend, frontend)"
        echo "  stop              Stop all services"
        echo "  restart           Stop + start"
        echo "  status            Show service health"
        echo "  logs [svc]        Tail logs (backend|frontend|build)"
        echo "  backup            Backup the operational database"
        echo "  install-launchd   Install persistent launchd services (auto-start on login)"
        echo "  uninstall-launchd Remove launchd services"
        exit 1
        ;;
esac
