"""Root test configuration.

The Steward App tests in ``tests/steward`` need the app's own environment
(FastAPI, psycopg, MLflow). Run them with
``uv run --project apps/steward pytest tests/steward``. The root dev group does
not install those packages, so the root run leaves that directory out rather
than failing at import.
"""
import importlib.util

collect_ignore = []
if any(importlib.util.find_spec(name) is None for name in ("fastapi", "psycopg")):
    collect_ignore.append("steward")
