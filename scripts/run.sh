#!/usr/bin/env bash
# Run the webhook app. Usage: scripts/run.sh [port]   (default port 8011)
set -euo pipefail

cd "$(dirname "$0")/.."

PORT="${1:-8011}"

exec "self-healing-webhook-pipeline-v2-venv/bin/uvicorn" main:app --host 127.0.0.1 --port "$PORT"
