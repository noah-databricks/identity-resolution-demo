# Snowflake read-back of reviewed Gold

Snowflake reads Databricks Gold through linked database `LARKHAVEN_DATABRICKS_GOLD`
(catalog integration `DATABRICKS_LARKHAVEN_GOLD`, Unity Catalog Iceberg REST with
vended credentials). Unity Catalog identifiers stay lowercase, so quote them.

## Status (26 September 2026)

Relinked to reader principal `b716a2c8-…`. Run as `LARKHAVEN_ANALYST` after the
Splink v4 release swap and Gold publish; every count equals Databricks:

| Table | Snowflake | Databricks |
|---|---|---|
| `customer_master` | 78,093 | 78,093 |
| `customer_identity_links` | 150,647 | 150,647 |
| `match_evidence` | 374,318 | 374,318 |
| `reviewed_customer_identity_links` | 150,647 (144,209 PIPELINE_RESOLVED, 6,438 REQUIRES_REVIEW) | same |
| `reviewed_customer_profiles` | 0 | 0 |
| `steward_decision_events` | error: failed to retrieve credentials | 0 |

`SYSTEM$CATALOG_LINK_STATUS` reports `executionState: RUNNING` with one failure
detail for `gold.steward_decision_events` ("not an Iceberg compatible table"); its
request id predates enabling UniForm on that table and it has not been replaced by
later link attempts.

`steward_decision_events` now has UniForm (IcebergCompatV2) but is a managed table in
Databricks default storage, which the reader cannot vend. Operator step (the table
is empty at the reset baseline; keep the renamed table until the new one is verified):

```sql
ALTER TABLE larkhaven_identity_demo.gold.steward_decision_events
  RENAME TO larkhaven_identity_demo.gold.steward_decision_events_managed_backup_20260926;
CREATE TABLE larkhaven_identity_demo.gold.steward_decision_events (
  event_id STRING, case_id STRING, source_run_id STRING, base_case_version BIGINT,
  applied_case_version BIGINT, actor STRING, mode STRING, action STRING,
  proposal_id STRING, trace_id STRING, content_digest STRING,
  memberships ARRAY<STRUCT<record_key: STRING, customer_id: STRING>>)
USING DELTA
LOCATION 's3://<your-bucket>/databricks/gold-exchange/steward_decision_events'
TBLPROPERTIES ('delta.columnMapping.mode'='name', 'delta.enableDeletionVectors'='false',
  'delta.enableIcebergCompatV2'='true', 'delta.universalFormat.enabledFormats'='iceberg');
```

## Checks

```bash
S=snowflake/bin/snow.sh
$S sql -q "SELECT SYSTEM\$CATALOG_LINK_STATUS('LARKHAVEN_DATABRICKS_GOLD')"
$S sql -q 'SHOW TABLES IN SCHEMA LARKHAVEN_DATABRICKS_GOLD."gold"'
$S sql -q 'SELECT "mapping_status", COUNT(*) FROM LARKHAVEN_DATABRICKS_GOLD."gold"."reviewed_customer_identity_links" GROUP BY 1 ORDER BY 1'
$S sql -q 'SELECT COUNT(*) FROM LARKHAVEN_DATABRICKS_GOLD."gold"."steward_decision_events"'
$S sql -q 'SELECT p."guest_identity", p."field_name", p."field_value", p."source_system", p."reviewed_by"
  FROM LARKHAVEN_DATABRICKS_GOLD."gold"."reviewed_customer_profiles" p
  JOIN LARKHAVEN_DATABRICKS_GOLD."gold"."reviewed_customer_identity_links" l
    ON l."customer_id" = p."guest_identity" AND l."record_key" = p."chosen_record_key"
  WHERE l."mapping_status" = '"'"'STEWARD_RESOLVED'"'"' ORDER BY 1, 2'
```

Expected at the reset baseline: 144,209 `PIPELINE_RESOLVED`, 6,438
`REQUIRES_REVIEW` (6,012 `STEWARD_QUEUE` + 426 `DEFERRED_OVERSIZED` by
`review_scope`), 0 events, 0 profile rows. After the table gained `review_scope`
and `deferred_case_key` (26 September 2026) Snowflake showed the new columns
within a minute of the republish. After one published decision the
counts match the Databricks SQL results for the same tables.
