#!/usr/bin/env python3
"""Print the compact summary of evaluation runs: show_run.py RELEASE_ID [mode]"""
import json, sys
sys.path.insert(0, __import__("os").path.dirname(__file__))
import sql
rid = sys.argv[1]; mode = sys.argv[2] if len(sys.argv) > 2 else "development"
_, rows = sql.run(f"""SELECT eval_id, resolver, summary_json FROM larkhaven_identity_demo.evaluation_splink_v4.runs
  WHERE release_id='{rid}' AND mode='{mode}' ORDER BY measured_at DESC LIMIT 1""")
for eid, res, js in rows:
    s = json.loads(js); o = s["overall"]; ci = s["overall_ci"]; le8 = s["strata"]["le8"]
    f = lambda x: "None" if x is None else f"{x:.4f}"
    print(eid, res)
    print(" pairwise P", f(o["pairwise_precision"]), ci.get("pairwise_precision"), "R", f(o["pairwise_recall"]), ci.get("pairwise_recall"))
    print(" bcubed   P", f(o["bcubed_precision"]), ci.get("bcubed_precision"), "R", f(o["bcubed_recall"]), ci.get("bcubed_recall"))
    print(" exact people", f(o["person_exact_resolution_rate"]), "multi", f(o["person_exact_resolution_rate_multi_record"]))
    print(" le8 pairwise P/R", f(le8["pairwise_precision"]), f(le8["pairwise_recall"]), "b3 P/R", f(le8["bcubed_precision"]), f(le8["bcubed_recall"]))
    for k in ("n2_3", "n4_8", "n9_20", "n21_plus"):
        m = s["strata"][k]; print(f"  {k}: P {f(m['pairwise_precision'])} R {f(m['pairwise_recall'])} b3P {f(m['bcubed_precision'])} b3R {f(m['bcubed_recall'])}")
    print(" tp/fp/fn", o["tp_pairs"], o["fp_pairs"], o["fn_pairs"], "candidates", s["candidates"])
    q = s["review_queue"]; print(" queue", {k: q[k] for k in ("review_pairs", "quarantined_auto_edges", "queue_records", "queue_record_share_release", "queue_record_share_population")})
    hn = s["hard_negatives"]; print(" HN", hn["n"], hn["protected_rate"], hn["protected_rate_accept_all_review"], hn["by_type"])
    print(" accept_all P/R", f(s["auto_plus_review_accept_all"]["pairwise_precision"]), f(s["auto_plus_review_accept_all"]["pairwise_recall"]),
          "oracle R", f(s["auto_plus_review_oracle"]["pairwise_recall"]))
    print(" gates", s["gates"]["checks"])
