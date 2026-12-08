"""Restricted, resolver-agnostic evaluator for Splink v4 (truth side; never imported by a resolver).

Derived from the frozen bake-off library (larkhaven-identity-resolution-bakeoff-hybrid/
bakeoff/bakeoff_eval_lib.py): same population rule, cell-formula pair counts and
person-resampled Poisson bootstrap. Additions: B-cubed precision/recall, person-size
strata, candidate recall, curated scenarios, leakage and repeat checks, and the v4
release gates.

Normalised input views (created by the caller):
  ev_mapping(record_key, cluster_id)                    frozen final clusters
  ev_review(left_record_key, right_record_key, kind)    steward work items (REVIEW pairs and
                                                        AUTO edges withheld by the graph)
  ev_decisions(left_record_key, right_record_key, decision)  frozen pair decisions
  ev_candidates(left_record_key, right_record_key)      frozen candidate pairs

Per-person contributions (for the bootstrap and strata), person p, cell (c,p) with n_cp records:
  tp_p = sum_c C(n_cp,2); fn_p = C(n_p,2) - tp_p; fp_p = sum_c n_cp*(n_c-n_cp)/2 (each false
  pair split half/half between its two people); B-cubed sums bp_p = sum_c n_cp^2/n_c,
  br_p = sum_c n_cp^2/n_p (record-level precision/recall summed over the person's records).
"""
import json

POISSON_CDF = [0.36787944, 0.73575888, 0.91969860, 0.98101184, 0.99634015, 0.99940582, 0.99991676]
WEIGHT_SQL = "CASE " + " ".join(f"WHEN u < {c} THEN {i}" for i, c in enumerate(POISSON_CDF)) + " ELSE 7 END"
CATALOG = "larkhaven_identity_demo"
EVAL_SCHEMA = f"{CATALOG}.evaluation_splink_v4"
STRATA = (("n1", 1, 1), ("n2_3", 2, 3), ("n4_8", 4, 8), ("le8", 1, 8), ("n9_20", 9, 20), ("n21_plus", 21, 10**6))
LEAK_PATTERN = (r"truth|corruption|scenario|expected_|evaluation_split|include_in_benchmark|"
                r"drift_tag|canonical_person|difficulty|household_id|person_index")

GATES = {
    "pairwise_precision_ge_0_995": "blocking",
    "bcubed_precision_ge_0_995": "blocking",
    "hard_negative_auto_ge_0_98": "blocking",
    "hard_negative_accept_all_review_ge_0_95": "blocking",
    "review_queue_le_5pct_records": "blocking",
    "zero_truth_visible_columns": "blocking",
    "repeat_identical_mapping_zero_new_aliases": "blocking",
    "seven_curated_scenarios": "blocking",
}

# G1 gate revision (decided by the demo owner on 2026-09-26, after holdout look 1).
# typo_sparse_booking (a sparse, contact-free record with a typo) passes when it is NOT
# auto-merged: REJECT or REVIEW, and the two records are not in the same cluster. Every
# other curated scenario keeps its exact expected decision. See CHANGELOG_SPLINK_V4.md, G1.
GATE_REVISION = "g1-typo-sparse-not-auto-merged"
SCENARIO_ACCEPTED_DECISIONS = {"typo_sparse_booking": {"REJECT", "REVIEW"}}


def scenario_passed(r):
    """Pass rule for one curated scenario row (dict with the scenarios() columns)."""
    key, actual, expected = r["scenario_key"], r["actual_decision"], r["expected_decision"]
    if key in SCENARIO_ACCEPTED_DECISIONS:
        return actual in SCENARIO_ACCEPTED_DECISIONS[key] and r["same_cluster"] is not True
    ok = actual == expected
    if expected == "AUTO_MATCH":
        ok = ok and bool(r["same_cluster"])
    elif expected == "REJECT":
        ok = ok and r["same_cluster"] is False
    return ok


def reassert_gates(summary):
    """Re-apply the current gate rules to a STORED evaluation summary (no labels read, no
    resolver run). Returns (scenarios, gates) with each scenario's pass flag recomputed."""
    sc = [{**x, "passed": scenario_passed(x)} for x in (summary.get("scenarios") or [])]
    return sc, gates({**summary, "scenarios": sc})


def ensure_tables(spark):
    spark.sql(f"CREATE SCHEMA IF NOT EXISTS {EVAL_SCHEMA}")
    spark.sql(f"""CREATE TABLE IF NOT EXISTS {EVAL_SCHEMA}.metrics (
      eval_id STRING, resolver STRING, mode STRING, release_id STRING, slice_type STRING,
      slice_value STRING, metric STRING, value DOUBLE, ci_low DOUBLE, ci_high DOUBLE,
      numerator DOUBLE, denominator DOUBLE, measured_at TIMESTAMP) USING DELTA""")
    spark.sql(f"""CREATE TABLE IF NOT EXISTS {EVAL_SCHEMA}.runs (
      eval_id STRING, resolver STRING, mode STRING, release_id STRING, resolver_ns STRING,
      truth_schema STRING, tag STRING, git_commit STRING, summary_json STRING,
      measured_at TIMESTAMP) USING DELTA""")
    spark.sql(f"""CREATE TABLE IF NOT EXISTS {EVAL_SCHEMA}.holdout_looks (
      look_number INT, tag STRING, git_commit STRING, release_id STRING, repeat_release_id STRING,
      eval_id STRING, gates_json STRING, metrics_json STRING, measured_at TIMESTAMP) USING DELTA""")
    spark.sql(f"""CREATE TABLE IF NOT EXISTS {EVAL_SCHEMA}.gate_reassertions (
      reassertion_id STRING, look_number INT, look_eval_id STRING, tag STRING, git_commit STRING,
      release_id STRING, gate_revision STRING, evaluator_commit STRING, original_gates_json STRING,
      gates_json STRING, scenarios_json STRING, note STRING, measured_at TIMESTAMP) USING DELTA""")
    spark.sql(f"""CREATE TABLE IF NOT EXISTS {EVAL_SCHEMA}.sealed_looks (
      dataset STRING, tag STRING, git_commit STRING, release_id STRING, eval_id STRING,
      summary_json STRING, measured_at TIMESTAMP) USING DELTA""")


def population(spark, truth_schema, condition, mapping_view="ev_mapping", out="ev_pop"):
    spark.sql(f"""CREATE OR REPLACE TEMP VIEW {out} AS
      SELECT m.record_key, m.cluster_id, t.truth_person_id, t.source_system, t.evaluation_split
      FROM {mapping_view} m JOIN {CATALOG}.{truth_schema}.identity_record_truth t
        ON t.identity_record_id = m.record_key WHERE {condition}""")
    n = spark.table(out).count()
    expected = spark.sql(f"SELECT count(*) FROM {CATALOG}.{truth_schema}.identity_record_truth t WHERE {condition}").first()[0]
    assert n == expected > 0, f"coverage mismatch: {n} vs {expected}"
    assert spark.sql(f"SELECT count(*) - count(DISTINCT record_key) FROM {out}").first()[0] == 0
    return n


def person_stats(spark, pop="ev_pop", out="ev_person_stats"):
    spark.sql(f"""CREATE OR REPLACE TEMP VIEW {out} AS
      WITH cells AS (SELECT cluster_id, truth_person_id, count(*) n FROM {pop} GROUP BY ALL),
      cl AS (SELECT cluster_id, sum(n) nc FROM cells GROUP BY ALL),
      j AS (SELECT c.*, cl.nc, sum(c.n) OVER (PARTITION BY c.truth_person_id) np
            FROM cells c JOIN cl USING (cluster_id))
      SELECT truth_person_id, max(np) np, CAST(sum(n*(n-1)/2) AS DOUBLE) tp, CAST(sum(n*(nc-n))/2.0 AS DOUBLE) fp,
        CAST(max(np)*(max(np)-1)/2 - sum(n*(n-1)/2) AS DOUBLE) fn,
        CAST(sum(n*n/nc) AS DOUBLE) bp, CAST(sum(n*n/np) AS DOUBLE) br,
        CASE WHEN count(*) = 1 AND max(nc) = max(np) THEN 1 ELSE 0 END exact
      FROM j GROUP BY truth_person_id""")


def point(spark, stats="ev_person_stats", where="true"):
    r = spark.sql(f"""SELECT CAST(sum(tp) AS DOUBLE) tp, CAST(sum(fp) AS DOUBLE) fp, CAST(sum(fn) AS DOUBLE) fn,
      CAST(sum(bp) AS DOUBLE) bp, CAST(sum(br) AS DOUBLE) br, CAST(sum(np) AS DOUBLE) n,
      CAST(sum(exact) AS DOUBLE) ex, CAST(count(*) AS DOUBLE) people,
      CAST(sum(CASE WHEN np>=2 THEN exact END) AS DOUBLE) ex2, CAST(count_if(np>=2) AS DOUBLE) people2
      FROM {stats} WHERE {where}""").first()
    tp, fp, fn = r.tp or 0, r.fp or 0, r.fn or 0
    div = lambda a, b: a / b if b else None
    return {"pairwise_precision": div(tp, tp + fp), "pairwise_recall": div(tp, tp + fn),
            "pairwise_f1": div(2 * tp, 2 * tp + fp + fn), "false_merge_pair_rate": div(fp, tp + fp),
            "bcubed_precision": div(r.bp, r.n), "bcubed_recall": div(r.br, r.n),
            "person_exact_resolution_rate": div(r.ex, r.people),
            "person_exact_resolution_rate_multi_record": div(r.ex2, r.people2),
            "tp_pairs": tp, "fp_pairs": fp, "fn_pairs": fn, "records": r.n, "people": r.people}


def bootstrap(spark, stats="ev_person_stats", where="true", reps=1000, seed="splink-v4-2026"):
    if not reps:
        return {}
    r = spark.sql(f"""
      WITH w AS (SELECT s.*, r.id rep,
          (abs(xxhash64(s.truth_person_id, r.id, '{seed}')) % 100000000) / 1.0e8 u
        FROM (SELECT * FROM {stats} WHERE {where}) s CROSS JOIN range({reps}) r),
      ww AS (SELECT *, {WEIGHT_SQL} wt FROM w),
      agg AS (SELECT rep, sum(wt*tp) tp, sum(wt*fp) fp, sum(wt*fn) fn, sum(wt*bp) bp, sum(wt*br) br,
          sum(wt*np) n, sum(wt*exact) ex, sum(wt) people FROM ww GROUP BY rep),
      m AS (SELECT tp/(tp+fp) p, tp/(tp+fn) r, bp/n b3p, br/n b3r, ex/people ex FROM agg)
      SELECT percentile(p, array(0.025,0.975)) p, percentile(r, array(0.025,0.975)) r,
        percentile(b3p, array(0.025,0.975)) b3p, percentile(b3r, array(0.025,0.975)) b3r,
        percentile(ex, array(0.025,0.975)) ex FROM m""").first()
    return {"pairwise_precision": r.p, "pairwise_recall": r.r, "bcubed_precision": r.b3p,
            "bcubed_recall": r.b3r, "person_exact_resolution_rate": r.ex}


class UF:
    def __init__(self):
        self.p = {}

    def find(self, x):
        p = self.p
        p.setdefault(x, x)
        while p[x] != x:
            p[x] = p[p[x]]
            x = p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra > rb:
                ra, rb = rb, ra
            self.p[rb] = ra


def augmented_mapping(spark, truth_schema, only_true, view):
    """Final clusters + steward items (every item accepted, or only truly-same = perfect steward)."""
    mapping = spark.table("ev_mapping").select("record_key", "cluster_id").collect()
    cond = "lt.truth_person_id = rt.truth_person_id" if only_true else "true"
    edges = spark.sql(f"""SELECT r.left_record_key a, r.right_record_key b FROM ev_review r
      JOIN {CATALOG}.{truth_schema}.identity_record_truth lt ON lt.identity_record_id = r.left_record_key
      JOIN {CATALOG}.{truth_schema}.identity_record_truth rt ON rt.identity_record_id = r.right_record_key
      WHERE {cond}""").collect()
    uf = UF()
    first = {}
    for row in mapping:
        uf.find(row.record_key)
        if row.cluster_id in first:
            uf.union(first[row.cluster_id], row.record_key)
        else:
            first[row.cluster_id] = row.record_key
    for e in edges:
        uf.union(e.a, e.b)
    rows = [(row.record_key, uf.find(row.record_key)) for row in mapping]
    spark.createDataFrame(rows, "record_key string, cluster_id string").createOrReplaceTempView(view)
    return len(edges)


def review_queue(spark, pop="ev_pop"):
    r = spark.sql(f"""WITH k AS (SELECT left_record_key k FROM ev_review UNION SELECT right_record_key FROM ev_review)
      SELECT (SELECT count(*) FROM ev_review) items,
        (SELECT count_if(kind='REVIEW') FROM ev_review) review_pairs,
        (SELECT count_if(kind<>'REVIEW') FROM ev_review) quarantined_auto_edges,
        (SELECT count(*) FROM k) queue_records,
        (SELECT count(*) FROM ev_mapping) release_records,
        (SELECT count(*) FROM k JOIN {pop} p ON p.record_key=k.k) population_queue_records,
        (SELECT count(*) FROM {pop}) population_records""").first().asDict()
    r = {k: float(v) for k, v in r.items()}
    r["queue_record_share_release"] = r["queue_records"] / r["release_records"]
    r["queue_record_share_population"] = r["population_queue_records"] / r["population_records"]
    return r


def candidate_recall(spark, pop="ev_pop"):
    rows = spark.sql(f"""WITH sizes AS (SELECT truth_person_id, count(*) np FROM {pop} GROUP BY 1),
      t AS (SELECT a.record_key l, b.record_key r, s.np FROM {pop} a JOIN {pop} b
        ON a.truth_person_id=b.truth_person_id AND a.record_key<b.record_key JOIN sizes s ON s.truth_person_id=a.truth_person_id)
      SELECT count(*) n, count(c.left_record_key) found, count_if(np<=8) n8, count_if(np<=8 AND c.left_record_key IS NOT NULL) found8
      FROM t LEFT JOIN ev_candidates c ON c.left_record_key=t.l AND c.right_record_key=t.r""").first()
    return {"candidate_recall": rows.found / rows.n if rows.n else None,
            "candidate_recall_le8": rows.found8 / rows.n8 if rows.n8 else None}


def hard_negatives(spark, truth_schema, hn_condition):
    rows = spark.sql(f"""SELECT h.scenario_type, count(*) n,
        count_if(lm.cluster_id <> rm.cluster_id) protected,
        count_if(lo.cluster_id <> ro.cluster_id) protected_if_accept_all_review
      FROM {CATALOG}.{truth_schema}.hard_negative_cases h
      JOIN {CATALOG}.{truth_schema}.identity_record_truth lt ON lt.identity_record_id = h.left_identity_record_id
      JOIN {CATALOG}.{truth_schema}.identity_record_truth rt ON rt.identity_record_id = h.right_identity_record_id
      JOIN ev_mapping lm ON lm.record_key = h.left_identity_record_id
      JOIN ev_mapping rm ON rm.record_key = h.right_identity_record_id
      JOIN ev_mapping_accept_all lo ON lo.record_key = h.left_identity_record_id
      JOIN ev_mapping_accept_all ro ON ro.record_key = h.right_identity_record_id
      WHERE NOT h.expected_same_person AND ({hn_condition}) GROUP BY ALL ORDER BY 1""").collect()
    n = sum(x.n for x in rows)
    p = sum(x.protected for x in rows)
    pa = sum(x.protected_if_accept_all_review for x in rows)
    return {"n": n, "protected": p, "protected_accept_all_review": pa,
            "protected_rate": p / n if n else None, "protected_rate_accept_all_review": pa / n if n else None,
            "by_type": {x.scenario_type: {"n": x.n, "protected": x.protected,
                                         "protected_accept_all_review": x.protected_if_accept_all_review}
                        for x in rows}}


def scenarios(spark):
    rows = spark.sql(f"""SELECT s.scenario_key, s.expected_same_person, s.expected_decision,
        coalesce(d.decision, 'REJECT') actual_decision, d.decision IS NOT NULL candidate_scored,
        lm.cluster_id = rm.cluster_id same_cluster
      FROM {CATALOG}.truth.curated_scenario_cases s
      LEFT JOIN ev_decisions d ON d.left_record_key = least(s.left_identity_record_id, s.right_identity_record_id)
        AND d.right_record_key = greatest(s.left_identity_record_id, s.right_identity_record_id)
      LEFT JOIN ev_mapping lm ON lm.record_key = s.left_identity_record_id
      LEFT JOIN ev_mapping rm ON rm.record_key = s.right_identity_record_id""").collect()
    return [{**r.asDict(), "passed": scenario_passed(r.asDict())} for r in rows]


def leakage(spark, tables):
    import re
    pattern = re.compile(LEAK_PATTERN, re.I)
    return [f"{t}.{c}" for t in tables for c in spark.table(t).columns if pattern.search(c)]


def gates(summary):
    """Release gates (blocking) evaluated on a summary produced by evaluate()."""
    hn, q = summary["hard_negatives"], summary["review_queue"]
    sc = summary.get("scenarios")
    rep = summary.get("repeat")
    checks = {
        "pairwise_precision_ge_0_995": (summary["overall"]["pairwise_precision"] or 0) >= 0.995,
        "bcubed_precision_ge_0_995": (summary["overall"]["bcubed_precision"] or 0) >= 0.995,
        "hard_negative_auto_ge_0_98": hn["n"] > 0 and hn["protected_rate"] >= 0.98,
        "hard_negative_accept_all_review_ge_0_95": hn["n"] > 0 and hn["protected_rate_accept_all_review"] >= 0.95,
        "review_queue_le_5pct_records": q["queue_record_share_release"] <= 0.05 and q["queue_record_share_population"] <= 0.05,
        "zero_truth_visible_columns": not summary["leakage"],
        "repeat_identical_mapping_zero_new_aliases": bool(rep) and rep["identical"] and rep["new_aliases"] == 0,
        "seven_curated_scenarios": bool(sc) and len(sc) == 7 and all(x["passed"] for x in sc),
    }
    ci = summary.get("overall_ci", {})
    info = {"pairwise_precision_ci_low": (ci.get("pairwise_precision") or [None])[0],
            "bcubed_precision_ci_low": (ci.get("bcubed_precision") or [None])[0]}
    return {"checks": checks, "all_blocking_passed": all(checks.values()), "reported": info,
            "gate_revision": GATE_REVISION}


def evaluate(spark, *, resolver, mode, release_id, resolver_ns, truth_schema, condition, hn_condition,
             eval_id, tables, reps=1000, with_scenarios=False, repeat=None, tag="", commit=""):
    """Compute and persist every metric; returns the summary dict (gates included)."""
    from pyspark.sql import functions as F
    ensure_tables(spark)
    out = []

    def add(slice_type, slice_value, metric, value, ci=None, num=None, den=None):
        lo, hi = (ci or [None, None])
        out.append((eval_id, resolver, mode, release_id, slice_type, str(slice_value), metric,
                    None if value is None else float(value), None if lo is None else float(lo),
                    None if hi is None else float(hi), None if num is None else float(num),
                    None if den is None else float(den)))

    summary = {"eval_id": eval_id, "resolver": resolver, "mode": mode, "release_id": release_id}
    summary["population_records"] = population(spark, truth_schema, condition)
    person_stats(spark)
    overall = point(spark)
    ci = bootstrap(spark, reps=reps)
    summary["overall"], summary["overall_ci"] = overall, ci
    for k, v in overall.items():
        add("overall", "all", k, v, ci.get(k))
    summary["strata"] = {}
    for name, lo, hi in STRATA:
        where = f"np BETWEEN {lo} AND {hi}"
        m = point(spark, where=where)
        mci = bootstrap(spark, where=where, reps=reps) if name == "le8" else {}
        summary["strata"][name] = {**m, "ci": mci}
        for k, v in m.items():
            add("person_size", name, k, v, mci.get(k))
    summary["candidates"] = candidate_recall(spark)
    for k, v in summary["candidates"].items():
        add("candidates", "all", k, v)

    q = review_queue(spark)
    summary["review_queue"] = q
    for k, v in q.items():
        add("review_queue", "all", k, v)
    for label, only_true in (("oracle", True), ("accept_all", False)):
        augmented_mapping(spark, truth_schema, only_true, f"ev_mapping_{label}")
        population(spark, truth_schema, condition, f"ev_mapping_{label}", f"ev_pop_{label}")
        person_stats(spark, f"ev_pop_{label}", f"ev_person_stats_{label}")
        m = point(spark, f"ev_person_stats_{label}")
        summary[f"auto_plus_review_{label}"] = m
        for k in ("pairwise_precision", "pairwise_recall", "bcubed_precision", "bcubed_recall"):
            add(f"auto_plus_review_{label}", "all", k, m[k])

    hn = hard_negatives(spark, truth_schema, hn_condition)
    summary["hard_negatives"] = hn
    add("hard_negative", "all", "protected_rate", hn["protected_rate"], num=hn["protected"], den=hn["n"])
    add("hard_negative", "all", "protected_rate_accept_all_review", hn["protected_rate_accept_all_review"],
        num=hn["protected_accept_all_review"], den=hn["n"])
    for k, v in hn["by_type"].items():
        add("hard_negative", k, "protected_rate", v["protected"] / v["n"], num=v["protected"], den=v["n"])
        add("hard_negative", k, "protected_rate_accept_all_review", v["protected_accept_all_review"] / v["n"],
            num=v["protected_accept_all_review"], den=v["n"])

    # Record-cohort slices (both records in cohort), as in the frozen evaluators.
    spark.sql(f"""CREATE OR REPLACE TEMP VIEW ev_pop_cohort AS
      SELECT p.*, concat(c.cohort_name, '=', c.cohort_value) cohort
      FROM ev_pop p JOIN {CATALOG}.{truth_schema}.identity_record_cohorts c ON c.identity_record_id = p.record_key""")
    cohort = spark.sql("""WITH cells AS (SELECT cohort, cluster_id, truth_person_id, count(*) n FROM ev_pop_cohort GROUP BY ALL),
      cl AS (SELECT cohort, cluster_id, sum(n) nc, sum(n*(n-1)/2) same FROM cells GROUP BY ALL),
      pe AS (SELECT cohort, truth_person_id, sum(n) np FROM cells GROUP BY ALL),
      a AS (SELECT cohort, sum(same) tp, sum(nc*(nc-1)/2 - same) fp FROM cl GROUP BY ALL),
      b AS (SELECT cohort, sum(np*(np-1)/2) tpairs FROM pe GROUP BY ALL)
      SELECT a.cohort, a.tp, a.fp, b.tpairs - a.tp fn FROM a JOIN b USING (cohort)""").collect()
    summary["record_cohorts"] = {}
    for r in cohort:
        p = r.tp / (r.tp + r.fp) if r.tp + r.fp else None
        rc = r.tp / (r.tp + r.fn) if r.tp + r.fn else None
        summary["record_cohorts"][r.cohort] = {"precision": p, "recall": rc, "true_pairs": r.tp + r.fn}
        add("record_cohort", r.cohort, "pairwise_precision", p, num=r.tp, den=r.tp + r.fp)
        add("record_cohort", r.cohort, "pairwise_recall", rc, num=r.tp, den=r.tp + r.fn)

    summary["leakage"] = leakage(spark, tables)
    if with_scenarios:
        summary["scenarios"] = scenarios(spark)
    if repeat:
        summary["repeat"] = repeat
    summary["gates"] = gates(summary)
    for k, v in summary["gates"]["checks"].items():
        add("gate", k, "passed", 1.0 if v else 0.0)

    spark.createDataFrame(out, """eval_id string, resolver string, mode string, release_id string,
      slice_type string, slice_value string, metric string, value double, ci_low double, ci_high double,
      numerator double, denominator double""").withColumn("measured_at", F.current_timestamp()) \
        .write.mode("append").saveAsTable(f"{EVAL_SCHEMA}.metrics")
    spark.createDataFrame([(eval_id, resolver, mode, release_id, resolver_ns, truth_schema, tag, commit,
                            json.dumps(summary, default=str))],
        "eval_id string, resolver string, mode string, release_id string, resolver_ns string, truth_schema string, "
        "tag string, git_commit string, summary_json string") \
        .withColumn("measured_at", F.current_timestamp()).write.mode("append").saveAsTable(f"{EVAL_SCHEMA}.runs")
    return summary
