from pathlib import Path
import re


ROOT = Path(__file__).parents[2]
README = (ROOT / "synthetic-data/README.md").read_text(encoding="utf-8").lower()
SQL = (ROOT / "synthetic-data/sql/01_generate.sql").read_text(encoding="utf-8").lower()


def test_source_ids_are_opaque_sha256_values():
    expression = re.search(r"sha2\(concat\('\{\{seed\}\}',':record:'.+?\),256\) source_record_id", SQL, re.S)
    assert expression


def test_no_cross_system_canonical_key_in_visible_contract():
    visible_contract = README.split("## visible contract", 1)[1].split("## restricted truth contract", 1)[0]
    for forbidden in ("truth_person_id", "person_index", "scenario_type", "evaluation_split"):
        assert forbidden not in visible_contract


def test_holdouts_and_truth_are_restricted_outputs():
    assert "standard_holdout" in SQL and "challenge_holdout" in SQL
    assert "restricted" in README and "revoke resolver" in README
