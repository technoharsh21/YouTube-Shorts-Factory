#!/usr/bin/env bash
set -euo pipefail

# YouTube Shorts Factory - Unified Service Starter (Background/Daemon mode)
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

mkdir -p runtime

is_running() {
  local pid=$1
  kill -0 "$pid" 2>/dev/null
}

echo "=== YouTube Shorts Factory Service Starter ==="

API_PID=""
WORKER_PID=""
WEB_PID=""

# 1. API Service
if [[ -f runtime/api.pid ]] && is_running "$(cat runtime/api.pid)"; then
  API_PID="$(cat runtime/api.pid)"
  echo "[API] Already running (PID: $API_PID)"
else
  PORT_PID=$(lsof -ti:8750 -sTCP:LISTEN 2>/dev/null || true)
  if [[ -n "$PORT_PID" ]]; then
    echo "[API] Port 8750 already in use (PID: $PORT_PID)"
    echo "$PORT_PID" > runtime/api.pid
    API_PID="$PORT_PID"
  else
    echo "[API] Starting ssf-api on http://127.0.0.1:8750..."
    setsid "$REPO_ROOT/.venv/bin/ssf-api" </dev/null >> "$REPO_ROOT/runtime/api.log" 2>&1 &
    API_PID=$!
    disown "$API_PID" 2>/dev/null || true
    echo "$API_PID" > runtime/api.pid
    echo "[API] Started (PID: $API_PID)"
  fi
fi

# 2. Worker Service
if [[ -f runtime/worker.pid ]] && is_running "$(cat runtime/worker.pid)"; then
  WORKER_PID="$(cat runtime/worker.pid)"
  echo "[Worker] Already running (PID: $WORKER_PID)"
else
  EXISTING_WORKER=$(pgrep -f "ssf-worker" 2>/dev/null || pgrep -f "shorts_factory.worker.main" 2>/dev/null || true)
  if [[ -n "$EXISTING_WORKER" ]]; then
    EXISTING_WORKER=$(echo "$EXISTING_WORKER" | head -n 1)
    echo "[Worker] Already running (PID: $EXISTING_WORKER)"
    echo "$EXISTING_WORKER" > runtime/worker.pid
    WORKER_PID="$EXISTING_WORKER"
  else
    echo "[Worker] Starting ssf-worker queue runner..."
    setsid "$REPO_ROOT/.venv/bin/ssf-worker" </dev/null >> "$REPO_ROOT/runtime/worker.log" 2>&1 &
    WORKER_PID=$!
    disown "$WORKER_PID" 2>/dev/null || true
    echo "$WORKER_PID" > runtime/worker.pid
    echo "[Worker] Started (PID: $WORKER_PID)"
  fi
fi

# 3. Web Service
if [[ -f runtime/web.pid ]] && is_running "$(cat runtime/web.pid)"; then
  WEB_PID="$(cat runtime/web.pid)"
  echo "[Web] Already running (PID: $WEB_PID)"
else
  PORT_PID=$(lsof -ti:3000 -sTCP:LISTEN 2>/dev/null || true)
  if [[ -n "$PORT_PID" ]]; then
    echo "[Web] Port 3000 already in use (PID: $PORT_PID)"
    echo "$PORT_PID" > runtime/web.pid
    WEB_PID="$PORT_PID"
  else
    echo "[Web] Starting Next.js UI on http://localhost:3000..."
    setsid bash -c "cd $REPO_ROOT && pnpm --prefer-offline web" </dev/null >> "$REPO_ROOT/runtime/web.log" 2>&1 &
    WEB_PID=$!
    disown "$WEB_PID" 2>/dev/null || true
    echo "$WEB_PID" > runtime/web.pid
    echo "[Web] Started (PID: $WEB_PID)"
  fi
fi

echo ""
echo "Waiting for services to become ready..."

# Wait for API to respond
API_READY=false
for i in {1..15}; do
  if curl -sf http://127.0.0.1:8750/health >/dev/null 2>&1; then
    API_READY=true
    break
  fi
  sleep 1
done

if [[ "$API_READY" = true ]]; then
  echo "✓ API is ready at http://127.0.0.1:8750 (docs: http://127.0.0.1:8750/docs)"
else
  echo "⚠ API did not respond to health check within 15s. Check runtime/api.log for details."
fi

# Wait for Web to respond
WEB_READY=false
for i in {1..20}; do
  if curl -sf http://localhost:3000 >/dev/null 2>&1; then
    WEB_READY=true
    break
  fi
  sleep 1
done

if [[ "$WEB_READY" = true ]]; then
  echo "✓ Web UI is ready at http://localhost:3000"
else
  echo "⚠ Web UI did not respond within 20s. Check runtime/web.log for details."
fi

if is_running "$WORKER_PID"; then
  echo "✓ Worker is running (PID: $WORKER_PID)"
else
  echo "⚠ Worker process exited unexpectedly. Check runtime/worker.log for details."
fi

echo ""
echo "=== All services launched ==="
echo "Web UI:      http://localhost:3000"
echo "Backend API: http://127.0.0.1:8750"
echo "Logs:        runtime/api.log, runtime/worker.log, runtime/web.log"
echo "Status:      bash scripts/status.sh  (or pnpm status)"
echo "Stop:        bash scripts/stop-all.sh (or pnpm stop:all)"
