#!/usr/bin/env bash
# Re-link Snowflake to Databricks Gold after the Gold-reader service principal is replaced.
# Snowflake cannot alter OAUTH_CLIENT_ID on a catalog integration that a linked database uses,
# so the linked database (a read-through link, no stored data) is dropped and recreated.
# Usage: gold-interop/relink_snowflake_gold.sh <gold-reader-application-id>
set -euo pipefail
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
app_id="$1"
tmp="$(mktemp /tmp/sfcat.XXXXXX)"; chmod 600 "$tmp"; trap 'rm -f "$tmp"' EXIT
secret="$(security find-generic-password -w -a "$app_id" -s larkhaven-databricks-gold-oauth)"
{
  echo "DROP DATABASE IF EXISTS LARKHAVEN_DATABRICKS_GOLD;"
  sed -e "s/__DATABRICKS_OAUTH_SECRET__/${secret}/" \
      -e "s/OAUTH_CLIENT_ID = '[^']*'/OAUTH_CLIENT_ID = '${app_id}'/" \
      "${repo_root}/gold-interop/snowflake_linked_catalog.sql.template"
  echo "SELECT SYSTEM\$CATALOG_LINK_STATUS('LARKHAVEN_DATABRICKS_GOLD');"
} > "$tmp"
unset secret
"${repo_root}/snowflake/bin/snow.sh" sql -f "$tmp" | grep -v -i secret
