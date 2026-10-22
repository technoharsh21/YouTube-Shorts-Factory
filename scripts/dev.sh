#!/usr/bin/env bash
set -euo pipefail

# YouTube Shorts Factory - Dev Interactive Mode (Single-Terminal Foreground)
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"
mkdir -p runtime

echo "=== YouTube Shorts Factory Dev (Interactive Mode) ==="
echo "Press Ctrl+C to stop all services."
echo ""

cleanup() {
  echo ""
  echo "Shutting down all services..."
  if [[ -n "${API_PID:-}" ]] && kill -0 "$API_PID" 2>/dev/null; then
    kill "$API_PID" 2>/dev/null || true
  fi
  if [[ -n "${WORKER_PID:-}" ]] && kill -0 "$WORKER_PID" 2>/dev/null; then
    kill "$WORKER_PID" 2>/dev/null || true
  fi
  if [[ -n "${WEB_PID:-}" ]] && kill -0 "$WEB_PID" 2>/dev/null; then
    pkill -P "$WEB_PID" 2>/dev/null || true
    kill "$WEB_PID" 2>/dev/null || true
  fi
  rm -f runtime/api.pid runtime/worker.pid runtime/web.pid
  wait 2>/dev/null || true
  echo "All services stopped."
}

trap cleanup EXIT INT TERM

# Start API
"$REPO_ROOT/.venv/bin/ssf-api" &
API_PID=$!
echo "$API_PID" > runtime/api.pid

# Start Worker
"$REPO_ROOT/.venv/bin/ssf-worker" &
WORKER_PID=$!
echo "$WORKER_PID" > runtime/worker.pid

# Start Web
if ! command -v pnpm &>/dev/null && [[ -s "$HOME/.nvm/nvm.sh" ]]; then
  export NVM_DIR="$HOME/.nvm"
  # shellcheck source=/dev/null
  source "$NVM_DIR/nvm.sh"
fi
pnpm web &
WEB_PID=$!
echo "$WEB_PID" > runtime/web.pid

# Wait for children
wait
