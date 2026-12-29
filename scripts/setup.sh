#!/usr/bin/env bash
# One-time project setup: virtual environment, dependencies, database migrations,
# and the .env settings for the full self-healing loop.
# Run from anywhere: it changes into the project root itself.
set -euo pipefail

cd "$(dirname "$0")/.."

VENV="driftwatch-venv"

if [ ! -d "$VENV" ]; then
    echo "Creating virtual environment: $VENV"
    python3 -m venv "$VENV"
fi

echo "Installing dependencies"
"$VENV/bin/pip" install -r requirements.txt

echo "Applying database migrations"
"$VENV/bin/alembic" upgrade head

# ---------------------------------------------------------------------------
# .env settings
# ---------------------------------------------------------------------------
ENV_FILE=".env"

if [ ! -f "$ENV_FILE" ]; then
    cp .env.example "$ENV_FILE"
fi

echo ""
echo "The app runs without any of these: webhooks are accepted, drift payloads"
echo "are queued. But the FULL self-healing loop (drift -> fix PR) needs:"
echo "  1. a fork of this repo on GitHub, then clone your fork (a plain folder"
echo "     copy of this project also runs)"
echo "  2. a GitHub token with repository permissions: Contents Read and write, Pull requests Read and write"
echo "  3. an LLM key"
echo "Run this script in the project root — it reads/writes everything there."
echo "Without these, drift payloads just stay queued — no PR is ever created."
echo "Press Enter to skip anything you don't have yet."

# prompt_set VAR_NAME "question" "default" — asks only when VAR_NAME is empty.
prompt_set() {
    local var_name="$1" question="$2" default="$3" answer
    if ! grep -q "^${var_name}=..*" "$ENV_FILE"; then
        read -rp "${question}: " answer
        [ -n "$answer" ] || answer="$default"
        sed -i "s#^${var_name}=.*#${var_name}=${answer}#" "$ENV_FILE"
    fi
}

prompt_set "GITHUB_REPO"  "Your fork (owner/name)" ""
prompt_set "GITHUB_TOKEN" "GitHub token"           ""
prompt_set "LLM_API_KEY"  "LLM API key"            ""
prompt_set "LLM_BASE_URL" "LLM base URL"           ""
prompt_set "LLM_MODEL"    "LLM model"              ""

chmod 600 "$ENV_FILE"
echo "Settings saved to .env"
echo ""
echo "Run the app with: scripts/run.sh"
