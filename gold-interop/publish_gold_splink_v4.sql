-- Publish the frozen Splink v4 release (splink-v4-rc1-bundle, bundle run 822190858264313)
-- into the demo Gold tables. Replaces the demo-hybrid-v2-3 content of the tables that
-- publish_gold.sql created, keeping their names, columns, external gold-exchange
-- locations, UniForm (Iceberg) properties and grants. Sources are the release stage's
-- Gold-compatible projections, pinned to the manifest's Delta version 2 so a later
-- release cannot change what is published. Row counts expected: 78,093 / 150,647 / 374,318.
-- Rollback: RESTORE TABLE larkhaven_identity_demo.gold.<table> TO VERSION AS OF 5
-- (version 5 is the last demo-hybrid-v2-3 publication, 2026-09-17).
-- Run with: python3 evaluation/splink_v4/sql.py -f gold-interop/publish_gold_splink_v4.sql

INSERT OVERWRITE larkhaven_identity_demo.gold.customer_master
  (resolution_run_id, resolver_version, customer_id, given_name, family_name, personal_email,
   work_email, personal_phone, work_phone, date_of_birth, home_address, work_address,
   company_name, source_record_count, source_systems, gold_updated_at)
SELECT resolution_run_id, resolver_version, customer_id, given_name, family_name, personal_email,
   work_email, personal_phone, work_phone, date_of_birth, home_address, work_address,
   company_name, source_record_count, source_systems, gold_updated_at
FROM larkhaven_identity_demo.resolution_splink_v4.gold_customer_master VERSION AS OF 2;;

INSERT OVERWRITE larkhaven_identity_demo.gold.customer_identity_links
  (customer_id, source_system, source_record_id, resolution_run_id, resolver_version,
   resolved_at, mapping_status, cluster_requires_review, strongest_edge_score)
SELECT customer_id, source_system, source_record_id, resolution_run_id, resolver_version,
   resolved_at, mapping_status, cluster_requires_review, strongest_edge_score
FROM larkhaven_identity_demo.resolution_splink_v4.gold_customer_identity_links VERSION AS OF 2;;

INSERT OVERWRITE larkhaven_identity_demo.gold.match_evidence
  (resolution_run_id, resolver_version, resolved_at, left_record_key, right_record_key,
   candidate_scope, candidate_routes, candidate_reasons, candidate_representations,
   evidence_score, decision, decision_explanation, rare_email_exact, rare_phone_exact,
   shared_email_exact, shared_phone_exact, name_exact, name_similarity, valid_dob_exact,
   valid_dob_contradiction, left_dob_is_default, right_dob_is_default, home_address_exact,
   address_similarity, name_ann_similarity, address_ann_similarity, safeguards_triggered)
SELECT resolution_run_id, resolver_version, resolved_at, left_record_key, right_record_key,
   candidate_scope, candidate_routes, candidate_reasons, candidate_representations,
   evidence_score, decision, decision_explanation, rare_email_exact, rare_phone_exact,
   shared_email_exact, shared_phone_exact, name_exact, name_similarity, valid_dob_exact,
   valid_dob_contradiction, left_dob_is_default, right_dob_is_default, home_address_exact,
   address_similarity, name_ann_similarity, address_ann_similarity, safeguards_triggered
FROM larkhaven_identity_demo.resolution_splink_v4.gold_match_evidence VERSION AS OF 2;;
