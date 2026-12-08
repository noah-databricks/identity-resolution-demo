-- Databricks owns these products. Snowflake consumes their Iceberg metadata.
CREATE OR REPLACE TABLE larkhaven_identity_demo.gold.customer_master
USING DELTA
LOCATION 's3://<your-bucket>/databricks/gold-exchange/customer_master'
TBLPROPERTIES (
  'delta.columnMapping.mode' = 'name',
  'delta.enableIcebergCompatV2' = 'true',
  'delta.universalFormat.enabledFormats' = 'iceberg'
)
COMMENT 'Resolved guest master owned and governed in Databricks.'
AS SELECT * FROM larkhaven_identity_demo.resolution.gold_customer_profile;

CREATE OR REPLACE TABLE larkhaven_identity_demo.gold.customer_identity_links
USING DELTA
LOCATION 's3://<your-bucket>/databricks/gold-exchange/customer_identity_links'
TBLPROPERTIES (
  'delta.columnMapping.mode' = 'name',
  'delta.enableIcebergCompatV2' = 'true',
  'delta.universalFormat.enabledFormats' = 'iceberg'
)
COMMENT 'Resolved customer-to-source links with resolver provenance.'
AS SELECT
  customer_id,
  source_system,
  source_record_id,
  resolution_run_id,
  resolver_version,
  resolved_at,
  mapping_status,
  cluster_requires_review,
  strongest_edge_score
FROM larkhaven_identity_demo.resolution.customer_mapping;

CREATE OR REPLACE TABLE larkhaven_identity_demo.gold.match_evidence
USING DELTA
LOCATION 's3://<your-bucket>/databricks/gold-exchange/match_evidence'
TBLPROPERTIES (
  'delta.columnMapping.mode' = 'name',
  'delta.enableIcebergCompatV2' = 'true',
  'delta.universalFormat.enabledFormats' = 'iceberg'
)
COMMENT 'Explainable pair decisions; restricted operational evidence, never truth.'
AS SELECT
  resolution_run_id,
  resolver_version,
  resolved_at,
  left_record_key,
  right_record_key,
  candidate_scope,
  candidate_routes,
  candidate_reasons,
  candidate_representations,
  evidence_score,
  decision,
  decision_explanation,
  rare_email_exact,
  rare_phone_exact,
  shared_email_exact,
  shared_phone_exact,
  name_exact,
  name_similarity,
  valid_dob_exact,
  valid_dob_contradiction,
  left_dob_is_default,
  right_dob_is_default,
  home_address_exact,
  address_similarity,
  name_ann_similarity,
  address_ann_similarity,
  safeguards_triggered
FROM larkhaven_identity_demo.resolution.match_decisions;
