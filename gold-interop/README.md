# Gold and Open Interoperability Workstream

## Objective

Publish the resolved customer data product in Databricks and prove that Snowflake
can consume it without copying matching logic into Snowflake.

## Gold Products

- Customer master
- Customer-to-source identity links
- Contact points and provenance
- Match evidence and resolver version
- Customer activity and value summary

## Responsibilities

- Define Gold ownership and quality expectations
- Apply Unity Catalog access controls
- Enable the required Iceberg compatibility mode
- Configure Unity Catalog Iceberg REST access for Snowflake
- Validate representative Snowflake queries

## Exit Criteria

Snowflake queries the selected Databricks Gold tables successfully and the demo can
show that the data remains governed and open without presenting Snowflake as the
identity-resolution engine.

## Implementation

`publish_gold.sql` materializes the resolver outputs as governed, externally
located Delta tables with Iceberg compatibility enabled. `grants.sql` gives a
dedicated, workspace-assigned service principal only `USE`, `SELECT`, catalog-level
`EXTERNAL USE SCHEMA`, and `EXTERNAL USE LOCATION` on the Gold exchange path.
`snowflake_linked_catalog.sql.template` creates a Snowflake linked database over
Unity Catalog's Iceberg REST endpoint. The OAuth secret is read from the local
macOS keychain at execution and is never rendered to disk or committed.

Snowflake preserves the lowercase Unity Catalog identifiers in the linked
database. Query them with quotes, for example
`LARKHAVEN_DATABRICKS_GOLD."gold"."customer_master"`. The template grants the
`LARKHAVEN_ANALYST` role access to current and future linked Iceberg tables.

## Live publication

The live Gold content comes from the Splink v4 release: `publish_gold_splink_v4.sql`
overwrites `customer_master`, `customer_identity_links` and `match_evidence` from the
pinned `splink-v4-rc1-bundle` projections (applied 26 September 2026). The Steward
App's `publish_reviews.py` rebuilds `reviewed_customer_identity_links`,
`reviewed_customer_profiles` and `steward_decision_events`. `publish_gold.sql` is the
retired hybrid publication used by the `demo` bundle job
`larkhaven-freeze-and-publish-gold`; do not run it, it would replace Splink Gold with
hybrid output. After the Gold-reader service principal is replaced, run
`relink_snowflake_gold.sh <application-id>`.
