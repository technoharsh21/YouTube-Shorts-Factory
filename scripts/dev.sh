#!/usr/bin/env bash
set -euo pipefail

# YouTube Shorts Factory - Dev Interactive Mode (Single-Terminal Foreground)
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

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
  wait 2>/dev/null || true
  echo "All services stopped."
}

trap cleanup EXIT INT TERM

# Start API
"$REPO_ROOT/.venv/bin/ssf-api" &
API_PID=$!

# Start Worker
"$REPO_ROOT/.venv/bin/ssf-worker" &
WORKER_PID=$!

# Start Web
pnpm web &
WEB_PID=$!

# Wait for children
wait
