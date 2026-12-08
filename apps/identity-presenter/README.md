# Larkhaven Identity Resolution Presenter App

A read-only Databricks App that serves the approved presenter explainer
(`apps/match-explainer-concepts/identity-resolution-presenter.html`). It does
not trigger or query the resolver pipeline. Scenario records, candidate routes,
Splink weights, probabilities and decisions are extracted from the Splink v4
release (`extract_release_evidence.py`); the vector universe is an
illustrative projection.

## Layout

| Path | Role |
|---|---|
| `app.py` | FastAPI: `/` presenter, `/api/scenarios`, `/api/scenarios/{index}`, `/health` |
| `models.py` | Pydantic scenario contract |
| `extract_release_evidence.py` | Read-only extraction of release evidence into `match-explainer-concepts/release-evidence.js` |
| `static/` | Generated copy of the presenter files. Do not edit |
| `scenarios.json` | Generated from `release-evidence.js` + `scenario-decision-trace.js`. Do not edit |
| `sync_presenter.py` | Regenerates `static/` and `scenarios.json`; `--check` reports drift |
| `app.yaml`, `requirements.txt` | Databricks Apps runtime (`python app.py` on `DATABRICKS_APP_PORT`) |
| `databricks.yml` | Bundle; excludes `venv/`, `.venv/`, `tests/`, caches, `pyproject.toml`, `uv.lock` |

## After a new resolver release or editing the presenter

```bash
python apps/identity-presenter/extract_release_evidence.py --profile <profile> --warehouse <warehouse-id> --release splink-v4-release  # deploy.sh runs this
python apps/identity-presenter/sync_presenter.py   # needs Node for scenarios.json
cd apps/identity-presenter && uv run --group dev pytest
```

`tests/test_presenter_sync.py` fails if `static/` or `scenarios.json` drifts
from the source presenter.

## Run locally

```bash
cd apps/identity-presenter
DATABRICKS_APP_PORT=8000 uv run python app.py   # http://127.0.0.1:8000
```

## Deploy

```bash
cd apps/identity-presenter
databricks bundle deploy -t demo -p <profile>
databricks bundle run identity_presenter -t demo -p <profile>
databricks apps get larkhaven-identity-presenter -p <profile>
```

The one-command install at the repository root (`./deploy.sh <profile>`) deploys this app too.
