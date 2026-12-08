-- Development-split diagnostics for one frozen release (labels: evaluation_splink_v4.dev_truth only).
-- usage: sql.py -f dev_diagnostics.sql rid=splink_v4_dev_1
-- 1) candidate pairs with both records in development: decision/reason by truth
SELECT d.decision, d.decision_reason, count_if(ta.truth_person_id=tb.truth_person_id) same_person,
  count_if(ta.truth_person_id<>tb.truth_person_id) different_people
FROM larkhaven_identity_demo.resolution_splink_v4.frozen_match_decisions_{{rid}} d
JOIN larkhaven_identity_demo.evaluation_splink_v4.dev_truth ta ON ta.record_key=d.left_record_key
JOIN larkhaven_identity_demo.evaluation_splink_v4.dev_truth tb ON tb.record_key=d.right_record_key
GROUP BY ALL ORDER BY 1,2;;
-- 2) graph-withheld AUTO edges by truth
SELECT q.reason, count_if(ta.truth_person_id=tb.truth_person_id) same_person,
  count_if(ta.truth_person_id<>tb.truth_person_id) different_people
FROM larkhaven_identity_demo.resolution_splink_v4.frozen_component_quarantine_{{rid}} q
JOIN larkhaven_identity_demo.evaluation_splink_v4.dev_truth ta ON ta.record_key=q.left_record_key
JOIN larkhaven_identity_demo.evaluation_splink_v4.dev_truth tb ON tb.record_key=q.right_record_key
GROUP BY ALL;;
-- 3) false-merge mass by the cluster: clusters containing >1 dev person, top by false pairs
WITH p AS (SELECT m.customer_id, t.truth_person_id, count(*) n
  FROM larkhaven_identity_demo.resolution_splink_v4.frozen_customer_mapping_{{rid}} m
  JOIN larkhaven_identity_demo.evaluation_splink_v4.dev_truth t USING(record_key) GROUP BY ALL),
c AS (SELECT customer_id, count(*) persons, sum(n) recs, (sum(n)*sum(n)-sum(n*n))/2 false_pairs FROM p GROUP BY 1)
SELECT persons, count(*) clusters, sum(false_pairs) false_pairs, max(recs) max_records FROM c WHERE persons>1 GROUP BY 1 ORDER BY 1;;
