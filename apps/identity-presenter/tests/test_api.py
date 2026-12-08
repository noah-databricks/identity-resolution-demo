"""Tests for the identity presenter API contract."""

import pytest
from fastapi.testclient import TestClient

from app import app


@pytest.fixture
def client():
    """FastAPI test client."""
    return TestClient(app)


def test_health(client):
    """Health check endpoint returns 200."""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"
    assert response.json()["app"] == "larkhaven-identity-presenter"


def test_scenarios_endpoint(client):
    """GET /api/scenarios returns all scenarios with release metadata."""
    response = client.get("/api/scenarios")
    assert response.status_code == 200

    data = response.json()
    assert "scenarios" in data
    assert "release_id" in data
    assert "freshness" in data

    # Should have exactly 6 scenarios
    assert len(data["scenarios"]) == 6


def test_scenario_structure(client):
    """Each scenario has the required fields."""
    response = client.get("/api/scenarios")
    scenarios = response.json()["scenarios"]

    required_scenario_fields = [
        "key", "short", "subtitle", "title", "route", "route_detail", "decision",
        "decision_class", "decision_rule", "outcome", "decision_reason",
        "match_probability", "match_weight", "prior_weight", "left", "right", "fields",
    ]

    for scenario in scenarios:
        for field in required_scenario_fields:
            assert field in scenario, f"Missing field: {field}"
        assert scenario["decision"] in ["AUTO_MATCH", "REJECT", "REVIEW"]
        # One evidence row per Splink comparison, in model order
        assert [f["splink_column"] for f in scenario["fields"]] == [
            "name_n", "personal_email_n", "personal_phone_n", "dob_usable", "home_address_n"]
        for field in scenario["fields"]:
            assert field["kind"] in ["support", "reject", "ignored", "insufficient", "caution"]
            for key in ("label", "result", "detail", "sql", "value", "level"):
                assert key in field


def test_weights_sum_to_match_weight(client):
    """Prior weight plus the per-comparison weights reproduce Splink's match weight."""
    for scenario in client.get("/api/scenarios").json()["scenarios"]:
        total = scenario["prior_weight"] + sum(f["weight"] for f in scenario["fields"])
        assert abs(total - scenario["match_weight"]) < 1e-6, scenario["key"]
        assert 0 <= scenario["match_probability"] <= 1


def test_records_have_values(client):
    """Left and right records have one value per evidence field."""
    for scenario in client.get("/api/scenarios").json()["scenarios"]:
        assert len(scenario["left"]["values"]) == len(scenario["right"]["values"]) == len(scenario["fields"])
        for side in ("left", "right"):
            assert len(scenario[side]["record_id"]) == 64
            assert scenario[side]["record_id"].startswith(scenario[side]["id"].rstrip("\u2026"))


def test_release_metadata(client):
    data = client.get("/api/scenarios").json()
    assert data["release_id"] == "splink-v4-release"
    assert "frozen_match_decisions_splink_v4_release" in data["freshness"]
    assert data["headline"]["release_records"] == 149341
    assert data["headline"]["customers"] == 77908


def test_release_decisions(client):
    """The six scenarios carry the release's decisions and decide_v4 reasons."""
    by_key = {s["key"]: s for s in client.get("/api/scenarios").json()["scenarios"]}
    expected = {
        "preferred-name": ("AUTO_MATCH", "PERSONAL_CONTACT_AND_DOB"),
        "corporate": ("REJECT", "VALID_DOB_CONFLICT"),
        "household": ("REJECT", "VALID_DOB_CONFLICT"),
        "default-dob": ("AUTO_MATCH", "BOTH_PERSONAL_CONTACTS"),
        "duplicate": ("AUTO_MATCH", "PERSONAL_CONTACT_AND_DOB"),
        "review": ("REVIEW", "INSUFFICIENT_EVIDENCE_REVIEW"),
    }
    assert {k: (s["decision"], s["decision_rule"]) for k, s in by_key.items()} == expected
    assert by_key["review"]["outcome"] == "Queued for a steward"


def test_scenario_by_index(client):
    """GET /api/scenarios/{index} returns single scenario."""
    response = client.get("/api/scenarios/0")
    assert response.status_code == 200
    scenario = response.json()

    # First scenario (after reordering) should be the preferred-name case
    assert scenario["key"] == "preferred-name"
    assert scenario["decision"] == "AUTO_MATCH"


def test_scenario_index_out_of_bounds(client):
    """GET /api/scenarios/{index} with an invalid index is a 404."""
    response = client.get("/api/scenarios/99")
    assert response.status_code == 404
    assert "not found" in response.json()["detail"]


def test_preferred_name_scenario(client):
    """The hero pair: Emily Zhang versus 张雨桐, linked by the governed rule despite a low model probability."""
    scenario = client.get("/api/scenarios/0").json()

    assert scenario["key"] == "preferred-name"
    assert scenario["decision"] == "AUTO_MATCH"
    assert scenario["decision_class"] == "auto-match"
    assert scenario["decision_rule"] == "PERSONAL_CONTACT_AND_DOB"
    assert scenario["match_probability"] < 0.25
    assert "policy, not the model alone" in scenario["decision_reason"]

    assert scenario["left"]["source"] == "pos"
    assert scenario["left"]["values"][0] == "Emily Zhang"
    assert scenario["right"]["source"] == "events"
    assert scenario["right"]["values"][0] == "张雨桐"

    kinds = {f["splink_column"]: f["kind"] for f in scenario["fields"]}
    assert kinds == {"name_n": "caution", "personal_email_n": "caution", "personal_phone_n": "support",
                     "dob_usable": "support", "home_address_n": "caution"}


def test_decision_classes(client):
    """Validate all decision_class values are CSS-safe."""
    response = client.get("/api/scenarios")
    scenarios = response.json()["scenarios"]

    valid_classes = {"auto-match", "reject", "review", "separate"}
    for scenario in scenarios:
        assert scenario["decision_class"] in valid_classes


def test_html_root(client):
    """GET / serves the presenter page."""
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "identity-resolution-presenter.js" in response.text


def test_presenter_assets_are_served(client):
    """Every asset the presenter page references is served with a 200."""
    import re

    html = client.get("/").text
    refs = re.findall(r'(?:src|href)="([^"#:]+)"', html)
    assert refs, "presenter references no local assets"
    for ref in refs:
        assert client.get("/" + ref).status_code == 200, ref
    assert client.get("/assets/lakeflow-jobs-lockup-no-db-full-color.svg").status_code == 200


def test_missing_value_is_null(client):
    """The payments record's missing email, phone and DOB are nulls, not placeholder dashes."""
    review = next(s for s in client.get("/api/scenarios").json()["scenarios"] if s["key"] == "review")
    assert review["right"]["values"][1:4] == [None, None, None]
