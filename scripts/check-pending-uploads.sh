#!/usr/bin/env bash
set -euo pipefail

# YouTube Shorts Factory - Check & Upload Pending/Overdue Shorts
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

exec "$REPO_ROOT/.venv/bin/python" -m shorts_factory.worker.check_pending "$@"
