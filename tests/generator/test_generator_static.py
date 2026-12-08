from pathlib import Path
import importlib.util
import sys


ROOT = Path(__file__).parents[2]
SQL = (ROOT / "synthetic-data/sql/01_generate.sql").read_text(encoding="utf-8")


def _load_runner():
    path = ROOT / "synthetic-data/generate.py"
    spec = importlib.util.spec_from_file_location("larkhaven_generate", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _visible_projection() -> str:
    marker = "CREATE OR REPLACE TABLE {{catalog}}.{{source_schema}}.source_identity_records"
    return SQL.split(marker, 1)[1].split("-- COMMAND ----------", 1)[0].lower()


def test_required_resolver_contract_columns_are_published():
    visible = _visible_projection()
    required = {
        "source_system", "source_record_id", "given_name", "family_name", "full_name",
        "personal_email", "work_email", "personal_phone", "work_phone", "date_of_birth",
        "home_address_line1", "home_suburb", "home_state", "home_postcode", "home_country",
        "work_address_line1", "work_suburb", "work_state", "work_postcode", "work_country",
        "company_name", "source_updated_at",
    }
    assert all(column in visible for column in required)


def test_visible_projection_has_no_truth_or_generator_metadata():
    projection = _visible_projection().split("from {{catalog}}.{{truth_schema}}", 1)[0]
    forbidden = ("truth_person_id", "person_index", "scenario_type", "evaluation_split", "generator_seed")
    assert not any(column in projection for column in forbidden)


def test_deterministic_sql_has_no_random_function():
    assert "rand(" not in SQL.lower()
    assert "random(" not in SQL.lower()
    assert "xxhash64(" in SQL.lower()


def test_expected_default_scale_is_declared():
    runner = (ROOT / "synthetic-data/generate.py").read_text(encoding="utf-8")
    assert '"61000"' in runner and '"500000"' in runner
    for count in ("120000", "200000", "80000", "30000", "400000"):
        assert f"range({count})" in SQL


def test_all_source_systems_are_present():
    for source in ("bookings", "ordering", "ticketing", "events", "pos", "payments"):
        assert f"'{source}'" in SQL


def test_hero_hard_negative_scenarios_are_pinned():
    scenarios = ("corporate_organiser", "household_shared_contact", "twins_similar_identity",
        "recycled_work_contact", "shared_payment_instrument", "venue_placeholder", "common_name_collision")
    assert all(scenario in SQL for scenario in scenarios)
    assert "false expected_same_person" in SQL.lower()


def test_contextual_ethan_example_is_pinned_but_not_labelled_visible():
    assert "ethan.marsh@workspace.com" not in SQL  # assembled from blinded fields
    assert "ethanm2000@hotmail.com" in SQL
    assert "context_shift_true_match" not in _visible_projection()


def test_evaluator_contract_is_present():
    for table in ("household_membership", "identity_record_truth", "identity_record_cohorts", "curated_scenario_cases", "hard_negative_cases"):
        assert f"{{{{truth_schema}}}}.{table}" in SQL
    for column in ("identity_record_id", "truth_person_id", "evaluation_split", "include_in_benchmark",
        "cohort_name", "cohort_value", "case_id", "left_identity_record_id", "right_identity_record_id",
        "presenter_narrative", "expected_same_person", "scenario_key", "expected_decision",
        "expected_candidate_route", "required_safeguard"):
        assert column in SQL


def test_identifier_validation():
    module = _load_runner()
    assert module._identifier("larkhaven_identity_demo", "--catalog") == "larkhaven_identity_demo"
    try:
        module._identifier("bad.name", "--catalog")
    except ValueError:
        pass
    else:
        raise AssertionError("unsafe identifier was accepted")
