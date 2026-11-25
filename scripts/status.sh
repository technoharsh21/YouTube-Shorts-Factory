#!/usr/bin/env bash
set -uo pipefail

# YouTube Shorts Factory - Service Status Checker
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "=== YouTube Shorts Factory Service Status ==="

# Check API
API_STATUS="STOPPED"
API_PID=""
if [[ -f runtime/api.pid ]] && kill -0 "$(cat runtime/api.pid)" 2>/dev/null; then
  API_PID="$(cat runtime/api.pid)"
  if curl -sf http://127.0.0.1:8750/health >/dev/null 2>&1; then
    API_STATUS="RUNNING (healthy, PID: $API_PID, URL: http://127.0.0.1:8750)"
  else
    API_STATUS="RUNNING (unresponsive, PID: $API_PID)"
  fi
else
  PORT_PID=$(lsof -ti:8750 -sTCP:LISTEN 2>/dev/null || true)
  if [[ -n "$PORT_PID" ]]; then
    PORT_PID=$(echo "$PORT_PID" | head -n 1)
    echo "$PORT_PID" > runtime/api.pid
    if curl -sf http://127.0.0.1:8750/health >/dev/null 2>&1; then
      API_STATUS="RUNNING (healthy, PID: $PORT_PID, URL: http://127.0.0.1:8750)"
    else
      API_STATUS="RUNNING (unresponsive, PID: $PORT_PID)"
    fi
  fi
fi

# Check Worker
WORKER_STATUS="STOPPED"
WORKER_PID=""
if [[ -f runtime/worker.pid ]] && kill -0 "$(cat runtime/worker.pid)" 2>/dev/null; then
  WORKER_PID="$(cat runtime/worker.pid)"
  WORKER_STATUS="RUNNING (PID: $WORKER_PID)"
else
  EXISTING_WORKER=$(pgrep -f "ssf-worker" 2>/dev/null || pgrep -f "shorts_factory.worker.main" 2>/dev/null || true)
  if [[ -n "$EXISTING_WORKER" ]]; then
    # Take first PID if multiple
    EXISTING_WORKER=$(echo "$EXISTING_WORKER" | head -n 1)
    echo "$EXISTING_WORKER" > runtime/worker.pid
    WORKER_STATUS="RUNNING (PID: $EXISTING_WORKER)"
  fi
fi

# Check Web
WEB_STATUS="STOPPED"
WEB_PID=""
if [[ -f runtime/web.pid ]] && kill -0 "$(cat runtime/web.pid)" 2>/dev/null; then
  WEB_PID="$(cat runtime/web.pid)"
  if curl -sf http://localhost:3000 >/dev/null 2>&1; then
    WEB_STATUS="RUNNING (healthy, PID: $WEB_PID, URL: http://localhost:3000)"
  else
    WEB_STATUS="RUNNING (starting or unresponsive, PID: $WEB_PID)"
  fi
else
  PORT_PID=$(lsof -ti:3000 -sTCP:LISTEN 2>/dev/null || true)
  if [[ -n "$PORT_PID" ]]; then
    PORT_PID=$(echo "$PORT_PID" | head -n 1)
    echo "$PORT_PID" > runtime/web.pid
    if curl -sf http://localhost:3000 >/dev/null 2>&1; then
      WEB_STATUS="RUNNING (healthy, PID: $PORT_PID, URL: http://localhost:3000)"
    else
      WEB_STATUS="RUNNING (starting or unresponsive, PID: $PORT_PID)"
    fi
  fi
fi

echo "API:    $API_STATUS"
echo "Worker: $WORKER_STATUS"
echo "Web:    $WEB_STATUS"
