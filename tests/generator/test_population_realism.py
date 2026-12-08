"""Static checks on the v4 reference data and the post-generation realism gate."""

from collections import defaultdict
from pathlib import Path
import csv
import importlib.util
import sys

import yaml


ROOT = Path(__file__).parents[2]
REFERENCE = ROOT / "synthetic-data/reference"
SQL = (ROOT / "synthetic-data/sql/01_generate.sql").read_text(encoding="utf-8")
GATE = (ROOT / "synthetic-data/sql/02_validate_realism.sql").read_text(encoding="utf-8")
WHEEL = 10_000_000


def _rows(name: str) -> list[dict]:
    with (REFERENCE / name).open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _load_runner():
    path = ROOT / "synthetic-data/generate.py"
    spec = importlib.util.spec_from_file_location("larkhaven_generate_realism", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _assert_partitioned(rows: list[dict], keys: tuple[str, ...]) -> None:
    groups = defaultdict(list)
    for row in rows:
        if int(row["lo"]) >= 0:
            groups[tuple(row[k] for k in keys)].append((int(row["lo"]), int(row["hi"])))
    assert groups
    for key, ranges in groups.items():
        ranges.sort()
        assert ranges[0][0] == 0, key
        assert ranges[-1][1] == WHEEL, key
        assert all(a[1] == b[0] for a, b in zip(ranges, ranges[1:])), key
        assert all(lo < hi for lo, hi in ranges), key


def test_weighted_reference_tables_cover_the_whole_wheel_without_gaps():
    _assert_partitioned(_rows("given_names.csv"), ("culture", "sex", "decade"))
    _assert_partitioned(_rows("family_names.csv"), ("culture",))
    _assert_partitioned(_rows("home_locality_weights.csv"), ("culture",))
    _assert_partitioned(_rows("email_domains.csv"), ("culture", "age_band"))
    _assert_partitioned(_rows("cultures.csv"), ())
    _assert_partitioned(_rows("overseas_localities.csv"), ())
    _assert_partitioned(_rows("employers.csv"), ())
    _assert_partitioned(_rows("street_names.csv"), ())
    _assert_partitioned(_rows("street_types.csv"), ())


def test_reference_name_pools_are_large_romanised_and_ascii():
    given = {r["name"] for r in _rows("given_names.csv")}
    family = {r["name"] for r in _rows("family_names.csv")}
    assert len(given) >= 1000
    assert len(family) >= 5000
    for name in given | family:
        assert name.isascii() and name.strip() == name and name, name


def test_gazetteer_triples_are_unique_and_weights_point_at_real_localities():
    localities = _rows("au_localities.csv")
    triples = {(r["suburb"], r["state"], r["postcode"]) for r in localities}
    assert len(triples) == len(localities)
    keys = {r["locality_key"] for r in localities}
    weighted = {r["locality_key"] for r in _rows("home_locality_weights.csv")}
    assert weighted <= keys
    assert len(weighted) >= 300


def test_employers_are_numerous_with_unique_plausible_domains():
    employers = _rows("employers.csv")
    domains = [r["domain"] for r in employers]
    assert len(employers) >= 200
    assert len(set(domains)) == len(domains)
    assert all(d.endswith((".com.au", ".com")) for d in domains)
    offices = {(r["office_suburb"], r["office_state"], r["office_postcode"]) for r in employers}
    triples = {(r["suburb"], r["state"], r["postcode"]) for r in _rows("au_localities.csv")}
    assert offices <= triples


def test_runner_schemas_match_committed_csv_headers():
    module = _load_runner()
    for table, columns in module.REFERENCE_TABLES.items():
        with (REFERENCE / f"{table}.csv").open(encoding="utf-8") as fh:
            header = next(csv.reader(fh))
        assert list(columns) == header, table


def test_every_query_statement_is_collected_so_assertions_execute():
    runner = (ROOT / "synthetic-data/generate.py").read_text(encoding="utf-8")
    assert 'startswith(("SELECT", "WITH"))' in runner
    assert ".collect()" in runner


def test_realism_gate_fails_on_names_localities_email_and_work_identity():
    gate = GATE.lower()
    assert gate.count("raise_error(") >= 5
    for band in ("given_names>=1000", "family_names>=5000", "full_names>=0.80*people",
                 "au_suburbs>=300", "invalid_au_triples=0", "gmail between 0.40 and 0.50",
                 "microsoft between 0.18 and 0.25", "icloud between 0.10 and 0.15",
                 "yahoo between 0.04 and 0.07", "au_isp between 0.05 and 0.10", "numbered<=0.35",
                 "employers_with_staff>=200", "email_without_company=0", "domain_mismatch=0"):
        assert band in gate, band


def test_generator_job_runs_the_realism_gate_after_generation():
    job = yaml.safe_load((ROOT / "deploy/resources/build.job.yml").read_text(encoding="utf-8"))
    tasks = job["resources"]["jobs"]["build"]["tasks"]
    by_key = {t["task_key"]: t for t in tasks}
    assert by_key["validate_data"]["depends_on"] == [{"task_key": "generate"}]
    params = by_key["validate_data"]["spark_python_task"]["parameters"]
    assert params[params.index("--stage") + 1] == "validate"


def test_native_script_is_limited_to_curated_presenter_scenarios():
    head, records = SQL.split("CREATE OR REPLACE TABLE {{catalog}}.{{truth_schema}}._identity_records_with_truth", 1)
    records = records.split("FROM finalised;", 1)[0]
    assert not any(ord(ch) > 0x2FFF for ch in head)
    for line in records.splitlines():
        if any(ord(ch) > 0x2FFF for ch in line):
            assert "hangul_english" in line or "english_chinese_name" in line, line


def test_source_corruptions_are_recorded_only_in_restricted_cohorts():
    assert "'corruption',corruption" in SQL
    visible = SQL.split("CREATE OR REPLACE TABLE {{catalog}}.{{source_schema}}.source_identity_records", 1)[1]
    visible = visible.split("-- COMMAND ----------", 1)[0].lower()
    assert "corruption" not in visible
