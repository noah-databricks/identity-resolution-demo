"""Sync the approved presenter into this Databricks App.

The single source of truth is ``apps/match-explainer-concepts``. This script
copies exactly the files the presenter page loads into ``static/`` and derives
``scenarios.json`` (served by ``/api/scenarios``) from the same
``release-evidence.js`` + ``scenario-decision-trace.js`` data the browser uses,
so the App can never drift from the approved presenter. ``release-evidence.js``
is itself generated from the resolver release by ``extract_release_evidence.py``.

    python apps/identity-presenter/sync_presenter.py          # write
    python apps/identity-presenter/sync_presenter.py --check  # fail on drift

Deriving scenarios.json needs Node.js; ``--check`` still verifies the static
copies when Node is unavailable.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
SOURCE_DIR = APP_DIR.parent / "match-explainer-concepts"
STATIC_DIR = APP_DIR / "static"
SCENARIOS_JSON = APP_DIR / "scenarios.json"

# Every file identity-resolution-presenter.html loads (HTML, CSS, scripts, images).
PRESENTER_FILES = [
    "identity-resolution-presenter.html",
    "identity-resolution-presenter.css",
    "identity-resolution-presenter.js",
    "presenter-cut-timing-trials.css",
    "presenter-cut-timing-trials.js",
    "release-evidence.js",
    "scenario-decision-trace.js",
    "assets/lakeflow-jobs-lockup-no-db-full-color.svg",
    "assets/unity-catalog-icon-full-color.svg",
    "assets/apache-iceberg-icon-full-color.svg",
    "assets/lakebase-icon-full-color.svg",
    "assets/ai-search-icon-full-color.svg",
    "assets/databricks-icon-full-color.svg",
    "assets/apps-icon-full-color.svg",
    "assets/unity-ai-gateway-icon-full-color.svg",
    "assets/lakeflow-jobs-icon-full-color.svg",
]

NODE_EXPORT = r"""
const fs = require('fs'), vm = require('vm');
const sandbox = {window: {}, document: {querySelector: () => null}};
vm.createContext(sandbox);
for (const file of process.argv.slice(1)) vm.runInContext(fs.readFileSync(file, 'utf8'), sandbox);
const snake = s => s.replace(/[A-Z]/g, c => '_' + c.toLowerCase());
const convert = v => Array.isArray(v) ? v.map(convert)
  : v && typeof v === 'object' ? Object.fromEntries(Object.entries(v).map(([k, x]) => [snake(k), convert(x)]))
  : v;
process.stdout.write(JSON.stringify(convert(sandbox.window.IDENTITY_SCENARIOS), null, 2) + '\n');
"""


def scenarios_from_source() -> str | None:
    node = shutil.which("node")
    if node is None:
        return None
    result = subprocess.run(
        [node, "-e", NODE_EXPORT, str(SOURCE_DIR / "release-evidence.js"), str(SOURCE_DIR / "scenario-decision-trace.js")],
        check=True, capture_output=True, text=True,
    )
    return result.stdout


def drift() -> list[str]:
    problems = []
    for name in PRESENTER_FILES:
        src, dst = SOURCE_DIR / name, STATIC_DIR / name
        if not dst.exists() or src.read_bytes() != dst.read_bytes():
            problems.append(f"static/{name} differs from match-explainer-concepts/{name}")
    expected = {p.relative_to(STATIC_DIR).as_posix() for p in STATIC_DIR.rglob("*") if p.is_file()}
    for extra in sorted(expected - set(PRESENTER_FILES)):
        problems.append(f"static/{extra} is not part of the presenter")
    derived = scenarios_from_source()
    if derived is not None and (not SCENARIOS_JSON.exists() or SCENARIOS_JSON.read_text(encoding="utf-8") != derived):
        problems.append("scenarios.json differs from scenario-decision-trace.js")
    return problems


def sync() -> None:
    if STATIC_DIR.exists():
        shutil.rmtree(STATIC_DIR)
    for name in PRESENTER_FILES:
        dst = STATIC_DIR / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SOURCE_DIR / name, dst)
    derived = scenarios_from_source()
    if derived is None:
        sys.exit("node is required to derive scenarios.json")
    SCENARIOS_JSON.write_text(derived, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if static/ or scenarios.json has drifted")
    args = parser.parse_args()
    if args.check:
        problems = drift()
        for problem in problems:
            print(problem)
        sys.exit(1 if problems else 0)
    sync()
    print(f"Synced {len(PRESENTER_FILES)} presenter files and scenarios.json")


if __name__ == "__main__":
    main()
