# Databricks notebook source
# MAGIC %md
# MAGIC # Restricted evaluation of frozen Splink v4 (and frozen v3-val8 baseline) releases
# MAGIC Only this notebook joins hidden labels. It writes only to `evaluation_splink_v4`.
# MAGIC Modes: `development` (tuning split), `holdout` (standard+challenge; max 3 looks, tagged
# MAGIC candidates only), `ood1` (contaminated, informational), `ood2` (sealed, exactly once).

# COMMAND ----------
import json
import re
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
import eval_lib as ev  # noqa: E402

for name, default in (("mode", "development"), ("release_id", ""), ("prefix", ""),
                      ("resolver", "splink-v4"), ("resolver_schema", "larkhaven_identity_demo.resolution_splink_v4"),
                      ("repeat_release_id", ""), ("tag", ""), ("commit", ""), ("reps", "1000")):
    dbutils.widgets.text(name, default)
mode, release_id, prefix = (dbutils.widgets.get(k) for k in ("mode", "release_id", "prefix"))
resolver, resolver_schema = dbutils.widgets.get("resolver"), dbutils.widgets.get("resolver_schema")
repeat_id, tag, commit = (dbutils.widgets.get(k) for k in ("repeat_release_id", "tag", "commit"))
reps = int(dbutils.widgets.get("reps"))
assert mode in {"development", "holdout", "ood1", "ood2"}, mode
assert resolver in {"splink-v4", "splink-v3-val8-baseline"}
assert re.fullmatch(r"[A-Za-z0-9_-]+", release_id)
assert not repeat_id or re.fullmatch(r"[A-Za-z0-9_-]+", repeat_id)
assert re.fullmatch(r"([a-z][a-z0-9]*_)?", prefix)
assert resolver_schema in {"larkhaven_identity_demo.resolution_splink_v4", "larkhaven_identity_demo.evaluation_splink_v4"}
ns = f"{resolver_schema}.{prefix}"
ev.ensure_tables(spark)

truth_schema = {"development": "truth", "holdout": "truth", "ood1": "ood_truth", "ood2": "ood2_truth"}[mode]
condition = {"development": "t.evaluation_split = 'development'", "holdout": "t.include_in_benchmark",
             "ood1": "t.include_in_benchmark", "ood2": "t.include_in_benchmark"}[mode]
hn_condition = {"development": "lt.evaluation_split='development' AND rt.evaluation_split='development'",
                "holdout": "NOT (lt.evaluation_split='development' AND rt.evaluation_split='development')",
                "ood1": "true", "ood2": "true"}[mode]
expected_prefix = {"development": "", "holdout": "", "ood1": "ood1_", "ood2": "ood2_"}[mode]
if resolver == "splink-v4":
    assert prefix == expected_prefix, f"{mode} must evaluate prefix '{expected_prefix}'"

# --- look accounting (fail closed, before touching labels) ---------------------------
if mode == "holdout" and resolver == "splink-v4":
    assert re.fullmatch(r"splink-v4-rc[123]", tag), "Holdout looks require a frozen rc tag"
    assert re.fullmatch(r"[0-9a-f]{40}", commit), "Holdout looks require the tagged commit SHA"
    looks = spark.sql(f"SELECT count(*) n, count_if(tag='{tag}') same FROM {ev.EVAL_SCHEMA}.holdout_looks").first()
    assert looks.n < 3, "Holdout budget (3 looks) exhausted"
    assert looks.same == 0, f"Tag {tag} already scored on the holdout"
if mode == "ood2":
    assert resolver == "splink-v4" and tag and re.fullmatch(r"[0-9a-f]{40}", commit)
    assert spark.sql(f"SELECT count(*) FROM {ev.EVAL_SCHEMA}.sealed_looks WHERE dataset='ood2'").first()[0] == 0, \
        "OOD-2 is sealed and has already been scored once"
    # Reserve the single look before reading labels so a crash cannot allow a retry.
    spark.sql(f"""INSERT INTO {ev.EVAL_SCHEMA}.sealed_looks VALUES ('ood2','{tag}','{commit}','{release_id}',
      'RESERVED',NULL,current_timestamp())""")

suffix = release_id.replace("-", "_")


def frozen(table, rid_suffix=suffix):
    name = f"{ns}frozen_{table}_{rid_suffix}"
    assert spark.catalog.tableExists(name), f"Must freeze before accessing truth: {name}"
    return name


mapping, decisions, pairs, quarantine = (frozen(t) for t in
    ("customer_mapping", "match_decisions", "candidate_pairs", "component_quarantine"))
spark.sql(f"CREATE OR REPLACE TEMP VIEW ev_mapping AS SELECT record_key, customer_id cluster_id FROM {mapping}")
spark.sql(f"""CREATE OR REPLACE TEMP VIEW ev_review AS
  SELECT left_record_key, right_record_key, 'REVIEW' kind FROM {decisions} WHERE decision = 'REVIEW'
  UNION ALL
  SELECT least(left_record_key, right_record_key), greatest(left_record_key, right_record_key),
    concat('QUARANTINED_', reason) FROM {quarantine}""")
spark.sql(f"CREATE OR REPLACE TEMP VIEW ev_decisions AS SELECT left_record_key, right_record_key, decision FROM {decisions}")
spark.sql(f"CREATE OR REPLACE TEMP VIEW ev_candidates AS SELECT left_record_key, right_record_key FROM {pairs}")

# Leakage scan: every resolver-visible table this release could expose.
# Only Delta tables/views (AI Search index objects are not readable as tables).
_cat, _sch = resolver_schema.split(".")
_names = [r.table_name for r in spark.sql(f"""SELECT table_name FROM {_cat}.information_schema.tables
  WHERE table_schema='{_sch}' AND table_type IN ('MANAGED','EXTERNAL','VIEW')""").collect()]
if resolver == "splink-v4":
    tables = [f"{resolver_schema}.{n}" for n in _names]
else:
    tables = [f"{resolver_schema}.{n}" for n in _names if n.endswith("_" + suffix)]

repeat = None
if repeat_id:
    rsuffix = repeat_id.replace("-", "_")
    other = frozen("customer_mapping", rsuffix)
    a = spark.table(mapping).select("record_key", "customer_id")
    b = spark.table(other).select("record_key", "customer_id")
    identical = a.exceptAll(b).count() == 0 and b.exceptAll(a).count() == 0
    aliases = spark.sql(f"SELECT count(*) FROM {ns}customer_id_alias WHERE release_id='{repeat_id}'").first()[0]
    repeat = {"repeat_release_id": repeat_id, "identical": identical, "new_aliases": aliases}

eval_id = f"{resolver}-{mode}-{release_id}-{uuid.uuid4().hex[:8]}"
summary = ev.evaluate(spark, resolver=resolver, mode=mode, release_id=release_id, resolver_ns=ns,
                      truth_schema=truth_schema, condition=condition, hn_condition=hn_condition,
                      eval_id=eval_id, tables=tables, reps=reps,
                      with_scenarios=(mode == "holdout"),
                      repeat=repeat, tag=tag, commit=commit)

if mode == "holdout" and resolver == "splink-v4":
    n = spark.sql(f"SELECT count(*) FROM {ev.EVAL_SCHEMA}.holdout_looks").first()[0]
    spark.createDataFrame([(n + 1, tag, commit, release_id, repeat_id, eval_id, json.dumps(summary["gates"], default=str),
                            json.dumps({k: summary[k] for k in ("overall", "overall_ci", "strata", "review_queue",
                                                                  "hard_negatives", "candidates")}, default=str))],
        "look_number int, tag string, git_commit string, release_id string, repeat_release_id string, eval_id string, "
        "gates_json string, metrics_json string").selectExpr("*", "current_timestamp() measured_at") \
        .write.mode("append").saveAsTable(f"{ev.EVAL_SCHEMA}.holdout_looks")
if mode == "ood2":
    spark.createDataFrame([(eval_id, json.dumps({k: summary[k] for k in ("overall", "overall_ci", "strata",
                            "hard_negatives", "review_queue", "gates")}, default=str))],
                          "eval_id string, summary_json string").createOrReplaceTempView("ev_sealed")
    spark.sql(f"""MERGE INTO {ev.EVAL_SCHEMA}.sealed_looks t USING ev_sealed s
      ON t.dataset='ood2' AND t.eval_id='RESERVED'
      WHEN MATCHED THEN UPDATE SET eval_id=s.eval_id, summary_json=s.summary_json""")

compact = {k: summary[k] for k in ("eval_id", "overall", "overall_ci", "candidates", "review_queue", "gates")}
compact["le8"] = summary["strata"]["le8"]
compact["hard_negatives"] = {k: v for k, v in summary["hard_negatives"].items() if k != "by_type"}
dbutils.notebook.exit(json.dumps(compact, default=str))
