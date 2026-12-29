#!/usr/bin/env bash
# One-time project setup: virtual environment, dependencies, database migrations.
# Run from anywhere: it changes into the project root itself.
set -euo pipefail

cd "$(dirname "$0")/.."

VENV="self-healing-webhook-pipeline-v2-venv"

if [ ! -d "$VENV" ]; then
    echo "Creating virtual environment: $VENV"
    python3 -m venv "$VENV"
fi

echo "Installing dependencies"
"$VENV/bin/pip" install -r requirements.txt

echo "Applying database migrations"
"$VENV/bin/alembic" upgrade head

echo "Setup complete. Run the app with: scripts/run.sh"
