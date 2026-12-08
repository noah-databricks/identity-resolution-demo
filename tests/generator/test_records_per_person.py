"""Static checks for the v4.1 heavy-tailed records-per-person model and its realism gate."""

from pathlib import Path

import yaml


ROOT = Path(__file__).parents[2]
SQL = (ROOT / "synthetic-data/sql/01_generate.sql").read_text(encoding="utf-8")
GATE = (ROOT / "synthetic-data/sql/02_validate_realism.sql").read_text(encoding="utf-8").lower()


def _section(start: str, end: str) -> str:
    return SQL.split(start, 1)[1].split(end, 1)[0]


def test_records_are_not_a_fixed_three_slots_per_person():
    assert "explode(sequence(0,2)) slot" not in SQL
    assert "explode(sequence(0,g.record_count-1))" in SQL
    runner = (ROOT / "synthetic-data/generate.py").read_text(encoding="utf-8")
    assert "profiles-per-person" not in runner and "{{profiles}}" not in SQL


def test_relationship_depth_is_driven_by_plausible_segments():
    relationships = _section("{{truth_schema}}.guest_relationships\nUSING DELTA", "-- COMMAND ----------")
    for segment in ("overseas_visitor", "hospitality_worker", "venue_local", "sydney_resident", "interstate_or_regional"):
        assert f"'{segment}'" in relationships
    # Overseas visitors never draw more than eight records; hospitality workers have the deepest tail.
    assert "WHEN 'overseas_visitor' THEN array(8800,9880,10000,10000)" in relationships
    assert "ELSE array(3500,6000,8000,9400) END cuts" in relationships
    assert "21+CAST(FLOOR(40*pow(depth_u,2.2)) AS INT)" in relationships


def test_curated_heroes_keep_exactly_three_v4_records():
    relationships = _section("{{truth_schema}}.guest_relationships\nUSING DELTA", "-- COMMAND ----------")
    assert "WHEN pinned_hero THEN 3 WHEN scenario_cohort THEN greatest(3,drawn_count)" in relationships
    assert "CAST(1+pmod(person_index*7+s*11,6) AS INT)" in relationships
    records = _section("{{truth_schema}}._identity_records_with_truth", "FROM finalised;")
    assert "WHEN g.person_index=60 AND slot IN (0,1) THEN 'bookings'" in records
    assert "IF(g.person_index<3300,\n      timestamp_seconds(UNIX_TIMESTAMP('2024-01-01 00:00:00')" in records


def test_contact_drift_is_restricted_and_ordered_by_capture_time():
    relationships = _section("{{truth_schema}}.guest_relationships\nUSING DELTA", "-- COMMAND ----------")
    assert "NOT scenario_cohort AND record_count>=2 drift_eligible" in relationships
    records = _section("{{truth_schema}}._identity_records_with_truth", "FROM finalised;")
    assert "coalesce(s.record_ts<s.personal_phone_changed_at,false)" in records
    assert "add_months(p.date_of_birth,216)" in relationships
    assert "'contact_drift',drift" in SQL
    visible = SQL.split("CREATE OR REPLACE TABLE {{catalog}}.{{source_schema}}.source_identity_records", 1)[1]
    visible = visible.split("-- COMMAND ----------", 1)[0].lower()
    for leaked in ("drift", "record_count", "visit_segment", "record_ts"):
        assert leaked not in visible


def test_realism_gate_bands_records_per_person_and_drift():
    assert "'records_per_person' gate" in GATE and "'contact_drift' gate" in GATE
    for band in ("share_1 between 0.55 and 0.65", "share_2_3 between 0.20 and 0.25",
                 "share_4_8 between 0.08 and 0.12", "share_9_20 between 0.03 and 0.06",
                 "share_21_60 between 0.005 and 0.015", "max_records<=60", "regulars_over_3_sources=0",
                 "overseas_1_2>=0.90", "local_depth_lift>=1.2", "min_source_records>=0.8*records/6",
                 "max_source_records<=1.2*records/6", "misordered=0", "underage_records=0"):
        assert band in GATE, band
    assert GATE.count("raise_error(") >= 7


def test_job_declares_the_v41_scale():
    job = yaml.safe_load((ROOT / "deploy/resources/build.job.yml").read_text(encoding="utf-8"))
    for task in job["resources"]["jobs"]["build"]["tasks"]:
        if not task.get("spark_python_task", {}).get("python_file", "").endswith("synthetic-data/generate.py"):
            continue
        params = task["spark_python_task"]["parameters"]
        assert params[params.index("--people") + 1] == "61000"
        assert params[params.index("--generator-version") + 1] == "4.1.0"
