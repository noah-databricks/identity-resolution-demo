#!/usr/bin/env python3
"""Re-assert the release gates on a STORED holdout look under the current gate rules.

usage: reassert_gates.py LOOK_NUMBER [--apply]

Reads the look's summary from evaluation_splink_v4.runs (written when the look was
taken), recomputes scenario pass flags and gates with eval_lib.reassert_gates, and with
--apply appends one row to evaluation_splink_v4.gate_reassertions. It does not run a
resolver, does not read any truth table, and does not write holdout_looks, so it is not a
new holdout look. Refuses to record a second re-assertion of the same look and revision.
"""
import json
import subprocess
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import eval_lib as ev  # noqa: E402
import sql  # noqa: E402

look = int(sys.argv[1])
apply = "--apply" in sys.argv[2:]
root = Path(__file__).resolve().parents[2]
dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--", "evaluation/splink_v4"],
                       capture_output=True, text=True, check=True).stdout.strip()
assert not (apply and dirty), "Commit evaluator changes before recording a re-assertion"
evaluator_commit = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True,
                                  text=True, check=True).stdout.strip()

_, rows = sql.run(f"""SELECT h.look_number, h.tag, h.git_commit, h.release_id, h.eval_id, h.gates_json, r.summary_json
  FROM {ev.EVAL_SCHEMA}.holdout_looks h JOIN {ev.EVAL_SCHEMA}.runs r ON r.eval_id = h.eval_id AND r.mode = 'holdout'
  WHERE h.look_number = {look}""")
assert len(rows) == 1, f"expected exactly one stored run for holdout look {look}, got {len(rows)}"
_, tag, commit, release_id, eval_id, original_gates, summary_json = rows[0]
scenarios, gates = ev.reassert_gates(json.loads(summary_json))

print(f"look {look} {tag} {commit[:7]} release {release_id} eval {eval_id}")
orig = json.loads(original_gates)["checks"]
for k, v in gates["checks"].items():
    print(f"  {k:45s} original={orig[k]!s:5s} reasserted={v}")
for x in scenarios:
    print(f"  scenario {x['scenario_key']:26s} expected={x['expected_decision']:10s} actual={x['actual_decision']:10s} "
          f"same_cluster={x['same_cluster']} passed={x['passed']}")
print("  all_blocking_passed:", gates["all_blocking_passed"], "revision:", ev.GATE_REVISION)
if not apply:
    sys.exit(0)

sql.run(f"""CREATE TABLE IF NOT EXISTS {ev.EVAL_SCHEMA}.gate_reassertions (
  reassertion_id STRING, look_number INT, look_eval_id STRING, tag STRING, git_commit STRING,
  release_id STRING, gate_revision STRING, evaluator_commit STRING, original_gates_json STRING,
  gates_json STRING, scenarios_json STRING, note STRING, measured_at TIMESTAMP) USING DELTA""")
_, dup = sql.run(f"""SELECT count(*) FROM {ev.EVAL_SCHEMA}.gate_reassertions
  WHERE look_number = {look} AND gate_revision = '{ev.GATE_REVISION}'""")
assert int(dup[0][0]) == 0, "This look was already re-asserted under this gate revision"


def lit(x):
    return "'" + str(x).replace("\\", "\\\\").replace("'", "\\'") + "'"


note = ("Gate revision G1 applied to stored holdout look results after look 1; no resolver run, "
        "no labels read, not a new holdout look (see CHANGELOG_SPLINK_V4.md G1)")
sql.run(f"""INSERT INTO {ev.EVAL_SCHEMA}.gate_reassertions VALUES (
  {lit('reassert-' + uuid.uuid4().hex[:8])}, {look}, {lit(eval_id)}, {lit(tag)}, {lit(commit)}, {lit(release_id)},
  {lit(ev.GATE_REVISION)}, {lit(evaluator_commit)}, {lit(original_gates)}, {lit(json.dumps(gates, default=str))},
  {lit(json.dumps(scenarios, default=str))}, {lit(note)}, current_timestamp())""")
print("recorded in", f"{ev.EVAL_SCHEMA}.gate_reassertions")
