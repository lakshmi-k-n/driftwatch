"""Pytest configuration: make the project modules importable from tests."""

import os
import sys
from pathlib import Path

# Project root is the parent of tests/; put it on sys.path so tests can
# `import target_record`, `import models`, etc.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Tests must never reach real external services through the local .env file.
# Set these to empty BEFORE any project module calls load_dotenv() (which
# does not override already-set variables). Individual tests can still set
# them with monkeypatch when they need to.
for _var in (
    "LLM_API_KEY",
    "LLM_BASE_URL",
    "LLM_MODEL",
    "GITHUB_TOKEN",
    "GITHUB_REPO",
    "GITHUB_API_URL",
):
    os.environ[_var] = ""
