# Snowflake Workstream

## Objective

Represent Larkhaven's source environment and prove governed interoperability with
Databricks without implementing matching logic in Snowflake.

## Responsibilities

- Validate trial account, cloud and region
- Configure secure authentication
- Create source databases, schemas and roles
- Configure an external volume for Snowflake-managed Iceberg
- Load blinded synthetic source tables
- Retain at least one native table to demonstrate query federation honestly
- Configure Snowflake to read selected Databricks Gold tables

## Boundaries

- No entity-resolution transformations in Snowflake
- No dbt matching logic
- No truth data or truth mappings
- No plaintext credentials in Git

## Exit Criteria

Databricks can read the intended Iceberg tables through catalog federation, the
fallback/native path is clearly identifiable, and Snowflake can query Databricks
Gold through the agreed open-table mechanism.

## Implemented layout

`sql/00_bootstrap.sql` creates the source database, schemas, warehouse and roles.
`sql/01_external_volume.sql.template` binds the private Sydney S3 storage created
under `infrastructure/aws`. `sql/02_source_tables.sql` deliberately creates both
native landing tables and Snowflake-managed Iceberg publication tables. The
resolver consumes only the Iceberg projection; no truth columns enter Snowflake.

After a synthetic load, `sql/03_publish_iceberg.sql` atomically refreshes the
catalog-federated tables and `sql/04_validate.sql` proves their row counts and
external-volume health. All scripts are idempotent except the explicit refresh.

The local `bin/snow.sh` wrapper obtains the short-lived `<SNOWFLAKE_USER>` programmatic
access token from macOS Keychain and injects it only into the child Snowflake CLI
process. `bin/apply_source_ddl.sh` is the repeatable bootstrap entry point. No
password, private key, OAuth secret, or token is stored in this repository.
