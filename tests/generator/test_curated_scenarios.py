from argparse import Namespace
from pathlib import Path
import importlib.util
import sys


ROOT = Path(__file__).parents[2]
SQL = (ROOT / "synthetic-data/sql/01_generate.sql").read_text(encoding="utf-8")
SQL_LOWER = SQL.lower()


SCENARIOS = {
    "hangul_english": ("AUTO_MATCH", "ANN_MULTILINGUAL", "MULTILINGUAL_CORROBORATION"),
    "corporate_shared_contact": ("REJECT", "DETERMINISTIC_SHARED_CONTACT", "PERSONAL_CONTRADICTION"),
    "household_parent_child": ("REJECT", "DETERMINISTIC_HOUSEHOLD", "VALID_DOB_CONFLICT"),
    "default_dob": ("AUTO_MATCH", "DETERMINISTIC_PERSONAL_CONTEXT", "IGNORE_SOURCE_DEFAULT_DOB"),
    "typo_sparse_booking": ("REVIEW", "ANN_NAME_OR_ADDRESS", "INSUFFICIENT_EVIDENCE_REVIEW"),
    "within_source_duplicate": ("AUTO_MATCH", "WITHIN_SOURCE", "WITHIN_SOURCE_ALLOWED"),
    "english_chinese_name": ("AUTO_MATCH", "ANN_ADDRESS_CONTEXT", "INDEPENDENT_CONTEXT_REQUIRED"),
}


def _load_runner():
    path = ROOT / "synthetic-data/generate.py"
    spec = importlib.util.spec_from_file_location("larkhaven_generate_scenarios", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _visible_projection() -> str:
    marker = "CREATE OR REPLACE TABLE {{catalog}}.{{source_schema}}.source_identity_records"
    return SQL.split(marker, 1)[1].split("-- COMMAND ----------", 1)[0]


def _args(seed: str) -> Namespace:
    return Namespace(
        catalog="larkhaven_identity_demo",
        source_schema="source",
        truth_schema="truth",
        seed=seed,
        generator_version="3.0.0",
        people=61_000,
        pos_rows=500_000,
    )


def test_all_seven_scenarios_have_restricted_decision_route_and_safeguard():
    assert "{{truth_schema}}.curated_scenario_cases" in SQL
    for scenario, (decision, route, safeguard) in SCENARIOS.items():
        assert f"('{scenario}'" in SQL
        assert f"'{decision}'" in SQL
        assert f"'{route}'" in SQL
        assert f"'{safeguard}'" in SQL


def test_scenario_metadata_is_absent_from_visible_projection():
    visible = _visible_projection().lower()
    forbidden = (
        "scenario_key",
        "scenario_type",
        "expected_same_person",
        "expected_decision",
        "expected_candidate_route",
        "required_safeguard",
        "presenter_narrative",
        "truth_person_id",
        "person_index",
        "slot",
    )
    assert not any(value in visible for value in forbidden)
    assert not any(scenario in visible for scenario in SCENARIOS)


def test_multilingual_and_sparse_observations_are_pinned():
    for value in (
        "김민준",
        "서울특별시 강남구 테헤란로 152",
        "152 Teheran-ro",
        "Emily",
        "Yutong",
        "张雨桐",
        "澳大利亚新南威尔士州悉尼码头街8号",
        "Mtailda",
        "Wlison",
        "7 Oxfrd Rd",
    ):
        assert value in SQL


def test_default_dob_is_a_source_distribution_not_a_single_fixture():
    assert "person_index BETWEEN 400 AND 799" in SQL
    assert "scenario_type='source_default_dob_population' AND source_system='events'" in SQL
    assert "count_if(date_of_birth=DATE '1957-05-01')>=25" in SQL
    assert "count_if(date_of_birth=DATE '1957-05-01')*1.0/count(*)>=0.005" in SQL


def test_within_source_duplicate_is_really_within_bookings():
    assert "g.person_index=60 AND slot IN (0,1) THEN 'bookings'" in SQL
    assert "left_source='bookings' AND right_source='bookings'" in SQL
    assert "left_source_record_id<>right_source_record_id" in SQL


def test_dangerous_preexisting_hard_negatives_remain_present():
    for scenario in (
        "corporate_organiser",
        "household_shared_contact",
        "twins_similar_identity",
        "recycled_work_contact",
        "shared_payment_instrument",
        "venue_placeholder",
        "common_name_collision",
    ):
        assert scenario in SQL_LOWER


def test_render_is_identical_for_an_identical_seed_and_changes_for_another_seed():
    module = _load_runner()
    template = (ROOT / "synthetic-data/sql/01_generate.sql").read_text(encoding="utf-8")
    first = module.render_sql(template, _args("stable-seed"))
    second = module.render_sql(template, _args("stable-seed"))
    changed = module.render_sql(template, _args("different-seed"))
    assert first == second
    assert first != changed
    assert "{{" not in first and "}}" not in first
