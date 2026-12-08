"""The App must serve exactly the approved presenter, with no divergent copy."""

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

import sync_presenter  # noqa: E402


def test_static_matches_source_presenter():
    problems = [p for p in sync_presenter.drift() if "scenarios.json" not in p]
    assert not problems, "Run python apps/identity-presenter/sync_presenter.py\n" + "\n".join(problems)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed to evaluate scenario-decision-trace.js")
def test_scenarios_json_matches_presenter_data():
    assert (APP_DIR / "scenarios.json").read_text(encoding="utf-8") == sync_presenter.scenarios_from_source()


def test_manifest_covers_every_presenter_reference():
    html = (sync_presenter.SOURCE_DIR / "identity-resolution-presenter.html").read_text(encoding="utf-8")
    refs = set(re.findall(r'(?:src|href)="([^"#:]+)"', html))
    for script in ("identity-resolution-presenter.js", "scenario-decision-trace.js", "presenter-cut-timing-trials.js"):
        refs |= set(re.findall(r'src="(assets/[^"]+)"', (sync_presenter.SOURCE_DIR / script).read_text(encoding="utf-8")))
    assert refs <= set(sync_presenter.PRESENTER_FILES)


def test_presenter_copy_has_no_em_dashes():
    for name in sync_presenter.PRESENTER_FILES:
        if name.endswith((".html", ".js")):
            text = (sync_presenter.SOURCE_DIR / name).read_text(encoding="utf-8")
            assert "—" not in text, f"em dash in {name}"


def test_bundle_never_uploads_local_environments():
    bundle = (APP_DIR / "databricks.yml").read_text(encoding="utf-8")
    for pattern in ("venv/**", ".venv/**", "tests/**"):
        assert pattern in bundle
    tracked = subprocess.run(["git", "ls-files", str(APP_DIR)], capture_output=True, text=True, cwd=APP_DIR).stdout
    assert "/venv/" not in tracked and "/.venv/" not in tracked
