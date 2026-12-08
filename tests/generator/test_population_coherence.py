from pathlib import Path


ROOT = Path(__file__).parents[2]
SQL = (ROOT / "synthetic-data/sql/01_generate.sql").read_text(encoding="utf-8")
SQL_LOWER = SQL.lower()


def _visible_projection() -> str:
    marker = "CREATE OR REPLACE TABLE {{catalog}}.{{source_schema}}.source_identity_records"
    return SQL.split(marker, 1)[1].split("-- COMMAND ----------", 1)[0].lower()


def test_population_uses_explicit_household_archetypes_and_roles():
    for archetype in ("solo", "couple", "family", "shared", "multigenerational", "twins"):
        assert f"'{archetype}'" in SQL_LOWER
    for role in ("resident", "partner", "parent", "adult_child", "roommate", "older_relative"):
        assert f"'{role}'" in SQL_LOWER
    assert "{{truth_schema}}.household_membership" in SQL
    assert "SELECT m.*,h.truth_household_id,h.household_archetype" not in SQL


def test_household_contract_validates_solo_size_and_surname_mix():
    assert "solo_households*1.0/households between 0.28 and 0.38" in SQL_LOWER
    assert "all_same*1.0/households between 0.38 and 0.58" in SQL_LOWER
    assert "partly_shared*1.0/households between 0.10 and 0.28" in SQL_LOWER
    assert "all_different*1.0/households between 0.25 and 0.48" in SQL_LOWER


def test_common_names_are_created_canonically_not_post_hoc():
    canonical = SQL.split("CREATE OR REPLACE TABLE {{catalog}}.{{truth_schema}}.canonical_people", 1)[1]
    canonical = canonical.split("CREATE OR REPLACE TABLE {{catalog}}.{{truth_schema}}.employment_history", 1)[0]
    assert "person_index BETWEEN 2600L AND 2999L" in canonical
    # Common-name pairs draw from the most frequent reference names, not a hand-typed short list.
    assert "common_given AS (" in canonical and "common_family AS (" in canonical
    assert "WHEN g.common_name_pair IS NOT NULL THEN cg.name" in canonical
    assert "WHEN g.common_name_pair IS NOT NULL THEN cf.name" in canonical
    shaped = SQL.split("), shaped AS (", 1)[1].split("FROM shaped;", 1)[0]
    assert "scenario_type IN ('twins_similar_identity','common_name_collision') THEN 'James'" not in shaped
    assert "scenario_type IN ('twins_similar_identity','common_name_collision') THEN 'Smith'" not in shaped


def test_email_generation_has_hidden_provenance_and_coherence_gates():
    for origin in ("NAME_BASED", "INITIALS", "OPAQUE_LEGACY"):
        assert f"'{origin}'" in SQL
    assert "count(*)=count(DISTINCT personal_email)" in SQL
    assert "common-name challenges must be coherent canonical identities" in SQL
    visible = _visible_projection()
    assert "personal_email_origin" not in visible
    assert "canonical_personal_email_origin" not in visible


def test_ranged_dob_rules_use_a_searched_case_expression():
    assert "CASE\n      WHEN person_index=10 THEN DATE '1991-02-14'" in SQL
    assert "CASE person_index\n      WHEN 10 THEN DATE '1991-02-14'" not in SQL


def test_hard_negative_pairing_uses_one_representative_per_person():
    hard_negatives = SQL.split("CREATE OR REPLACE TABLE {{catalog}}.{{truth_schema}}.hard_negative_cases", 1)[1]
    hard_negatives = hard_negatives.split("CREATE OR REPLACE TEMP VIEW _profile_ranked", 1)[0]
    assert "AND slot=0" in hard_negatives
    assert "FROM candidates WHERE pair_rank=1" in hard_negatives
    assert "person_index<>right_person_index" in hard_negatives
