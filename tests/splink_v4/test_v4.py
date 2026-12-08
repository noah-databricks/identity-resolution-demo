import ast
import re
import sys
from datetime import date
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "resolution/splink_v4"
sys.path.insert(0, str(ROOT / "resolution"))
sys.path.insert(0, str(ROOT / "evaluation/splink_v4"))

from splink_v4 import policy  # noqa: E402
from splink_v4.graph import components, reconcile  # noqa: E402
from splink_v4.normalization import (dob_compatible, dob_variant, family_variant,  # noqa: E402
                                     given_variant)
from splink_v4.search import index_name  # noqa: E402


def features(**kw):
    base = {k: None for k in policy.INPUTS}
    base.update({k: False for k in policy.INPUTS if k not in {
        "match_probability", "dob_variant", "given_variant", "family_variant", "ann_address_rank",
        "ann_name_rank", "email_given_names", "phone_given_names", "name_token_overlap",
        "name_edit_similarity", "address_edit_similarity"}})
    base.update({"match_probability": 0.0, "given_variant": "EXACT", "family_variant": "EXACT"})
    base.update(kw)
    return base


def decide(**kw):
    return policy.decide(features(**kw))


# --- source / truth boundary -------------------------------------------------------

def test_source_projection_equals_visible_contract():
    module = ast.parse((PACKAGE / "source.py").read_text())
    declaration = next(node for node in module.body if isinstance(node, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == "SOURCE_COLUMNS" for t in node.targets))
    columns = ast.literal_eval(declaration.value.func.value).split()
    contract = yaml.safe_load((ROOT / "contracts/source_identity_records.yml").read_text())
    assert set(columns) == set(contract["columns"])


def test_resolver_is_truth_blind_and_never_alters_federation():
    text = "\n".join(p.read_text().lower() for p in PACKAGE.rglob("*") if p.suffix in {".py", ".sql", ".md"})
    for forbidden in ("larkhaven_identity_demo.truth", "truth_person_id", "evaluation_split",
                      "include_in_benchmark", "scenario_key", "evaluation_splink_v4", "ood_truth",
                      "ood2_truth", "alter connection"):
        assert forbidden not in text, forbidden


def test_resolver_only_writes_v4_schema():
    run = (PACKAGE / "run.py").read_text()
    assert 'assert schema == "larkhaven_identity_demo.resolution_splink_v4"' in run
    deploy = (PACKAGE / "deploy.py").read_text()
    assert 'SCHEMA = "larkhaven_identity_demo.resolution_splink_v4"' in deploy


def test_prevalence_rule_has_no_record_count_threshold():
    from splink_v4 import source
    rule = source.shared_rule("email", "e") if source.PROFILE_VERSION != "v3-equivalent" else ""
    assert "record_count" not in rule and "name_count" not in rule


def test_index_names_are_prefixed():
    assert index_name("c.resolution_splink_v4.", "name") == "c.resolution_splink_v4.splink_v4_identity_name_idx"
    assert index_name("c.resolution_splink_v4.ood2_", "address") == "c.resolution_splink_v4.splink_v4_ood2_identity_address_idx"


# --- normalisation -----------------------------------------------------------------

def test_dob_variants():
    assert dob_variant(date(1985, 3, 4), date(1985, 4, 3)) == "DAY_MONTH_SWAP"
    assert dob_variant(date(1985, 3, 4), date(1985, 3, 4)) == "EXACT"
    assert dob_variant(date(1985, 3, 4), date(1986, 3, 4)) == "YEAR_DIGIT"
    assert dob_variant(date(1985, 3, 4), date(1990, 7, 21)) == "CONFLICT"
    assert dob_variant(None, date(1990, 7, 21)) is None
    assert dob_compatible(date(1985, 3, 4), date(1985, 4, 3))
    assert not dob_compatible(date(1985, 3, 4), date(1986, 3, 4))


def test_given_and_family_variants():
    assert given_variant("Jessica", "Jess") == "NICKNAME"
    assert given_variant("Susan", "Sue") == "NICKNAME"
    assert given_variant("Benjaman", "Benjamin") == "TYPO"
    assert given_variant("Jeet", "Jete") == "TYPO"
    assert given_variant("J", "Jessica") == "INITIAL"
    assert given_variant("Sophia", "Angela") == "CONFLICT"
    assert given_variant(None, "Angela") is None
    assert family_variant("O'Neill", "ONeill") == "EXACT"
    assert family_variant("Smith-Jones", "Smith") == "TOKEN"
    assert family_variant("Pabst", "Leung") == "CONFLICT"


# --- policy ------------------------------------------------------------------------

def test_v3_reference_policy_is_unchanged():
    assert policy.decide_v3(.99999, shared_context=True)[0] == "REJECT"
    assert policy.decide_v3(.99999, personal_contact=True, dob_conflict=True)[0] == "REJECT"
    assert policy.decide_v3(.01, personal_contact=True, dob_agreement=True)[0] == "AUTO_MATCH"


def test_v4_contradictions_reject():
    if not policy.POLICY_VERSION.startswith("p1"):
        return
    assert decide(dob_variant="CONFLICT", personal_email_exact=True, match_probability=1.0)[0] == "REJECT"
    assert decide(personal_email_exact=True, given_variant="CONFLICT", family_variant="CONFLICT")[0] == "REJECT"


def test_v4_entry_variants_do_not_block_personal_contact():
    if not policy.POLICY_VERSION.startswith("p1"):
        return
    assert decide(dob_variant="DAY_MONTH_SWAP", personal_phone_exact=True)[0] == "AUTO_MATCH"
    assert decide(personal_email_exact=True, given_variant="NICKNAME")[0] == "AUTO_MATCH"


def test_v4_similarity_alone_never_auto_matches():
    if not policy.POLICY_VERSION.startswith("p1"):
        return
    assert decide(match_probability=0.99999, name_exact=True, address_agreement=True)[0] != "AUTO_MATCH"
    assert decide(match_probability=0.999, shared_context=True, name_exact=False,
                  given_variant="CONFLICT")[0] == "REJECT"


# --- graph -------------------------------------------------------------------------

def test_bridge_cannot_bypass_dob_conflict():
    groups, rejected = components({"a": "1980-01-01", "b": None, "c": "2000-01-01"},
                                  [("a", "b", .999), ("b", "c", .998)])
    assert groups["a"] == groups["b"] != groups["c"]
    assert rejected == [("b", "c", "COMPONENT_DOB_CONFLICT")]


def test_compatible_dob_variants_can_join_a_component():
    from splink_v4.release import _dob_compatible
    groups, rejected = components({"a": "1980-03-04", "b": None, "c": "1980-04-03", "d": "1981-03-04"},
                                  [("a", "b", .999), ("b", "c", .998), ("c", "d", .997)],
                                  dob_compatible=_dob_compatible)
    assert groups["a"] == groups["b"] == groups["c"] != groups["d"]
    assert rejected == [("c", "d", "COMPONENT_DOB_CONFLICT")]


def test_cannot_link_applies_transitively():
    groups, rejected = components(dict.fromkeys("abc"), [("a", "b", 1), ("b", "c", .99)], [("a", "c")])
    assert groups["a"] != groups["c"]
    assert rejected[0][2] == "COMPONENT_CANNOT_LINK"


def test_permutations_produce_identical_graph():
    records = dict.fromkeys("abcd")
    edges = [("b", "c", .99), ("a", "b", .99), ("c", "d", .99)]
    assert components(records, edges) == components(records, list(reversed(edges)))


def test_repeat_is_idempotent_with_zero_aliases():
    groups = {"a": "a", "b": "a", "c": "c"}
    first, _ = reconcile(groups, {}, {}, "r1")
    second, aliases = reconcile(groups, first, {v: "2026" for v in first.values()}, "r2")
    assert first == second and not aliases


# --- evaluator ---------------------------------------------------------------------

def test_evaluator_guards_holdout_and_sealed_ood2():
    code = (ROOT / "evaluation/splink_v4/evaluate.py").read_text()
    assert 'assert looks.n < 3, "Holdout budget (3 looks) exhausted"' in code
    assert 'splink-v4-rc[123]' in code
    assert "OOD-2 is sealed and has already been scored once" in code
    assert code.index("sealed_looks VALUES") < code.index("ev.evaluate(")
    assert "Must freeze before accessing truth" in code


def test_gates_are_not_weakened():
    import eval_lib
    src = (ROOT / "evaluation/splink_v4/eval_lib.py").read_text()
    for needle in ('>= 0.995', '["protected_rate"] >= 0.98', '["protected_rate_accept_all_review"] >= 0.95',
                   '<= 0.05', 'new_aliases"] == 0', 'len(sc) == 7'):
        assert needle in src
    assert set(eval_lib.GATES) == {
        "pairwise_precision_ge_0_995", "bcubed_precision_ge_0_995", "hard_negative_auto_ge_0_98",
        "hard_negative_accept_all_review_ge_0_95", "review_queue_le_5pct_records",
        "zero_truth_visible_columns", "repeat_identical_mapping_zero_new_aliases", "seven_curated_scenarios"}


def test_g1_scenario_revision_is_limited_to_typo_sparse_booking():
    import eval_lib
    assert eval_lib.SCENARIO_ACCEPTED_DECISIONS == {"typo_sparse_booking": {"REJECT", "REVIEW"}}
    row = lambda key, exp, act, same: {"scenario_key": key, "expected_decision": exp,
                                       "actual_decision": act, "same_cluster": same}
    for act in ("REJECT", "REVIEW"):
        assert eval_lib.scenario_passed(row("typo_sparse_booking", "REVIEW", act, False))
    assert not eval_lib.scenario_passed(row("typo_sparse_booking", "REVIEW", "AUTO_MATCH", True))
    assert not eval_lib.scenario_passed(row("typo_sparse_booking", "REVIEW", "REVIEW", True))
    # Every other scenario still needs its exact expected decision.
    assert not eval_lib.scenario_passed(row("default_dob", "AUTO_MATCH", "REVIEW", False))
    assert not eval_lib.scenario_passed(row("corporate_shared_contact", "REJECT", "REVIEW", False))
    assert eval_lib.scenario_passed(row("household_parent_child", "REJECT", "REJECT", False))


def test_gate_reassertion_is_not_a_holdout_look():
    code = (ROOT / "evaluation/splink_v4/reassert_gates.py").read_text()
    assert "holdout_looks" in code and "INSERT INTO {ev.EVAL_SCHEMA}.gate_reassertions" in code
    assert "INSERT INTO {ev.EVAL_SCHEMA}.holdout_looks" not in code and "truth." not in code


def test_person_stats_bcubed_oracle():
    """B-cubed closed form on a toy clustering, checked against a brute-force oracle."""
    truth = {"a": 1, "b": 1, "c": 1, "d": 2, "e": 2}
    cluster = {"a": "x", "b": "x", "c": "y", "d": "y", "e": "z"}
    brute_p = sum(len([s for s in truth if cluster[s] == cluster[r] and truth[s] == truth[r]]) /
                  len([s for s in truth if cluster[s] == cluster[r]]) for r in truth) / len(truth)
    cells = {}
    for r in truth:
        cells[(cluster[r], truth[r])] = cells.get((cluster[r], truth[r]), 0) + 1
    nc = {c: sum(v for (cc, _), v in cells.items() if cc == c) for c in set(cluster.values())}
    closed = sum(n * n / nc[c] for (c, _), n in cells.items()) / len(truth)
    assert abs(brute_p - closed) < 1e-12
    assert re.search(r"sum\(n\*n/nc\) AS DOUBLE\) bp", (ROOT / "evaluation/splink_v4/eval_lib.py").read_text())


def test_steward_cases_mirror_importer_bounds():
    from splink_v4.release import steward_cases
    sizes = {"big": 45, "small": 8, "q": 3, "other": 2, "lonely": 1}
    count, deferred = steward_cases(sizes, ["big", "q"], [("big", "small"), ("q", "other")],
                                    {("big", "big"): 900, ("big", "small"): 1, ("q", "q"): 3})
    assert count == 2
    assert set(deferred) == {"big", "small"} and deferred["big"][1] == 53
    count, deferred = steward_cases({"a": 50}, ["a"], [], {("a", "a"): 1226})
    assert set(deferred) == {"a"}


def test_p4_household_patterns_are_rejected_not_queued():
    if policy.POLICY_VERSION < "p4":
        return
    assert decide(personal_email_exact=True, given_variant="CONFLICT", family_variant="EXACT") == \
        ("REJECT", "SHARED_CONTACT_DIFFERENT_GIVEN")
    assert decide(name_exact=True, address_agreement=True, postcode_agreement=True,
                  personal_email_conflict=True)[0] == "REJECT"
    assert decide(name_exact=True, address_agreement=True, postcode_agreement=True) == \
        ("AUTO_MATCH", "NAME_AND_FULL_ADDRESS")
    assert decide(dob_variant="EXACT", family_variant="EXACT", given_variant="CONFLICT")[1] == \
        "SAME_BIRTH_FAMILY_GIVEN_CONFLICT"
    assert decide(dob_variant="EXACT", name_exact=True) == ("AUTO_MATCH", "NAME_AND_DOB")
    assert decide(match_probability=0.7, given_variant="TYPO")[0] == "REVIEW"


def test_steward_forced_groups_override_the_dob_veto_and_cannot_links_hold():
    records = {"a": "1990-01-01", "b": "1985-05-05", "c": None, "d": None}
    # The pipeline would veto a+b on DOB; a steward merged them. c and d a steward kept apart.
    groups, rejected = components(records, [("c", "d", 0.99), ("a", "c", 0.2)],
                                  forbidden=[("c", "d")], max_size=50,
                                  dob_compatible=dob_compatible, forced=[["a", "b"]])
    assert groups["a"] == groups["b"]
    assert groups["c"] != groups["d"]
    assert ("c", "d", "COMPONENT_CANNOT_LINK") in rejected


def test_steward_ids_persist_through_reconcile():
    groups = {"a": "a", "b": "a", "c": "c"}
    previous = {"a": "cus_steward", "b": "cus_steward", "c": "cus_old"}
    mapping, aliases = reconcile(groups, previous, {"cus_old": "2026-10-02", "cus_steward": "9999"}, "run2")
    assert mapping == {"a": "cus_steward", "b": "cus_steward", "c": "cus_old"} and aliases == []
