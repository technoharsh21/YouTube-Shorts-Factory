#!/usr/bin/env bash
set -uo pipefail

# YouTube Shorts Factory - Unified Service Stopper
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "=== Stopping YouTube Shorts Factory Services ==="

stop_pid() {
  local name=$1
  local pid_file=$2

  if [[ -f "$pid_file" ]]; then
    local pid
    pid=$(cat "$pid_file")
    if kill -0 "$pid" 2>/dev/null; then
      echo "Stopping $name (PID: $pid)..."
      pkill -P "$pid" 2>/dev/null || true
      kill "$pid" 2>/dev/null || true
      for i in {1..5}; do
        if ! kill -0 "$pid" 2>/dev/null; then
          break
        fi
        sleep 1
      done
      if kill -0 "$pid" 2>/dev/null; then
        echo "Force killing $name (PID: $pid)..."
        kill -9 "$pid" 2>/dev/null || true
      fi
    else
      echo "$name is not running (stale PID file)."
    fi
    rm -f "$pid_file"
  fi
}

stop_pid "Web" "runtime/web.pid"
stop_pid "Worker" "runtime/worker.pid"
stop_pid "API" "runtime/api.pid"

# Fallback cleanup for lingering processes
pkill -f "ssf-worker" 2>/dev/null || true
pkill -f "ssf-api" 2>/dev/null || true
pkill -f "shorts_factory.worker.main" 2>/dev/null || true
pkill -f "shorts_factory.api.main" 2>/dev/null || true

API_LEFTOVER=$(lsof -ti:8750 2>/dev/null || true)
if [[ -n "$API_LEFTOVER" ]]; then
  echo "Cleaning up lingering process on port 8750 (PID: $API_LEFTOVER)..."
  kill -9 $API_LEFTOVER 2>/dev/null || true
fi

WEB_LEFTOVER=$(lsof -ti:3000 2>/dev/null || true)
if [[ -n "$WEB_LEFTOVER" ]]; then
  echo "Cleaning up lingering process on port 3000 (PID: $WEB_LEFTOVER)..."
  kill -9 $WEB_LEFTOVER 2>/dev/null || true
fi

echo "✓ All services stopped."
