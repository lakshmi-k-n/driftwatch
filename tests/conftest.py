"""Pytest configuration: make the project modules importable from tests."""
import sys
from pathlib import Path

# Project root is the parent of tests/; put it on sys.path so tests can
# `import target_record`, `import models`, etc.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
