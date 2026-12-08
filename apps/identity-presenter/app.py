"""FastAPI app that serves the Larkhaven identity-resolution presenter.

- ``/`` serves the approved presenter page from ``static/`` (a byte-identical
  copy of ``apps/match-explainer-concepts``, maintained by sync_presenter.py).
- ``/api/scenarios`` serves the six curated scenario pairs with their release
  evidence, derived from the same JavaScript data the presenter renders.
- ``/health`` is a lightweight readiness probe.

The app is read-only. It serves evidence extracted from the Splink v4 resolver
release (``extract_release_evidence.py``); it does not trigger or query the
resolver pipeline at runtime. The vector universe remains an illustrative
projection.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from models import Scenario, ScenariosResponse

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
PRESENTER = STATIC_DIR / "identity-resolution-presenter.html"
SCENARIOS = [Scenario.model_validate(item) for item in json.loads((APP_DIR / "scenarios.json").read_text(encoding="utf-8"))]


def _release_evidence() -> dict:
    text = (STATIC_DIR / "release-evidence.js").read_text(encoding="utf-8")
    start, end = text.index("=") + 1, text.rstrip().rindex(";")
    return json.loads(text[start:end])


RELEASE = _release_evidence()

app = FastAPI(
    title="Larkhaven Identity Resolution Presenter",
    description="Presenter explainer: candidate retrieval through governed identity decisions.",
    version="0.2.0",
)


@app.get("/health", tags=["health"])
def health() -> dict:
    return {
        "status": "healthy",
        "app": "larkhaven-identity-presenter",
        "presenter": PRESENTER.exists(),
        "release_id": RELEASE["release"]["release_id"],
        "scenarios": len(SCENARIOS),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/api/scenarios", response_model=ScenariosResponse, tags=["scenarios"])
def get_scenarios() -> ScenariosResponse:
    return ScenariosResponse(
        scenarios=SCENARIOS,
        release_id=RELEASE["release"]["release_id"],
        freshness=(f"Extracted {RELEASE['release']['extracted_at']} from "
                   f"{RELEASE['release']['decisions_table']}; vector projection is illustrative"),
        headline=RELEASE["headline"],
    )


@app.get("/api/scenarios/{scenario_index}", response_model=Scenario, tags=["scenarios"])
def get_scenario(scenario_index: int) -> Scenario:
    if not 0 <= scenario_index < len(SCENARIOS):
        raise HTTPException(status_code=404, detail=f"Scenario {scenario_index} not found; valid range is 0-{len(SCENARIOS) - 1}")
    return SCENARIOS[scenario_index]


@app.get("/", include_in_schema=False)
def presenter() -> FileResponse:
    return FileResponse(PRESENTER, media_type="text/html")


app.mount("/", StaticFiles(directory=STATIC_DIR), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("DATABRICKS_APP_PORT", "8000")))
