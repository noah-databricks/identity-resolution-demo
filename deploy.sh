#!/usr/bin/env bash
# One-line deploy of the whole Larkhaven identity-resolution demo into a Databricks workspace.
#
#   ./deploy.sh <cli-profile>               full build (a few hours on first run)
#   ./deploy.sh <cli-profile> --skip-build  redeploy apps and re-import an existing release
#
# Needs: Databricks CLI >= 1.17 authenticated for <cli-profile>, uv, jq, node. The workspace needs
# serverless jobs, AI Search, Lakebase, Databricks Apps and the system.ai GPT and Claude models.
#
# Optional environment:
#   CATALOG=<name>              catalog to use (default larkhaven_identity_demo); an existing one is reused
#   CATALOG_STORAGE_ROOT=s3://… managed location for a new catalog (needed on Default Storage accounts,
#                               unless you create the catalog in the UI first)
#   SOURCE_TABLE=<cat.sch.tbl>  resolver input, e.g. a Snowflake-federated table (default: generated UC table)
set -euo pipefail

PROFILE="${1:?usage: ./deploy.sh <cli-profile> [--skip-build]}"
SKIP_BUILD="${2:-}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUNDLE="$ROOT/deploy"
RELEASE_ID="splink-v4-release"
LAKEBASE_ENDPOINT="projects/larkhaven-steward/branches/production/endpoints/primary"
CATALOG="${CATALOG:-larkhaven_identity_demo}"
SOURCE_TABLE="${SOURCE_TABLE:-$CATALOG.source.source_identity_records}"
BUNDLE_VARS=(--var "catalog=$CATALOG" --var "source_table=$SOURCE_TABLE")
db() { databricks "$@" -p "$PROFILE"; }
step() { printf '\n==> %s\n' "$*"; }

for tool in databricks uv jq node; do command -v "$tool" >/dev/null || { echo "missing: $tool" >&2; exit 1; }; done
db current-user me >/dev/null || { echo "profile $PROFILE is not authenticated: databricks auth login -p $PROFILE" >&2; exit 1; }

step "Ensuring catalog $CATALOG exists"
if ! db catalogs get "$CATALOG" >/dev/null 2>&1; then
  if [[ -n "${CATALOG_STORAGE_ROOT:-}" ]]; then
    db catalogs create "$CATALOG" --storage-root "$CATALOG_STORAGE_ROOT" --comment "Larkhaven guest identity resolution demo (synthetic data)" >/dev/null
  elif ! db catalogs create "$CATALOG" --comment "Larkhaven guest identity resolution demo (synthetic data)" >/dev/null; then
    echo "Could not create catalog $CATALOG. On Default Storage accounts either create it in the UI" >&2
    echo "(Catalog > + > Default Storage) and rerun, or set CATALOG_STORAGE_ROOT, or set CATALOG to an existing catalog." >&2
    exit 1
  fi
fi

step "Deploying bundle: schemas, AI Search endpoint, warehouse, Lakebase, model service, jobs, apps"
(cd "$BUNDLE" && db bundle deploy "${BUNDLE_VARS[@]}")

if [[ "$SKIP_BUILD" != "--skip-build" ]]; then
  step "Building data and the Splink release (generate, embed, AI Search, score, cluster, publish Gold)"
  (cd "$BUNDLE" && db bundle run build "${BUNDLE_VARS[@]}" --params "release_id=$RELEASE_ID")
fi

SUMMARY="$(cd "$BUNDLE" && db bundle summary "${BUNDLE_VARS[@]}" -o json)"
WAREHOUSE_ID="$(jq -r '.resources.sql_warehouses.demo_warehouse.id' <<<"$SUMMARY")"
PGHOST="$(db postgres get-endpoint "$LAKEBASE_ENDPOINT" -o json | jq -r '.status.hosts.host')"
export DATABRICKS_CONFIG_PROFILE="$PROFILE" PGHOST PGDATABASE=databricks_postgres LAKEBASE_ENDPOINT LARKHAVEN_CATALOG="$CATALOG"

step "Starting the Steward app (creates its Lakebase schema)"
(cd "$BUNDLE" && db bundle run steward "${BUNDLE_VARS[@]}")

step "Importing release $RELEASE_ID into the Steward review queue"
MANIFEST="$(mktemp -t larkhaven-manifest).json"; trap 'rm -f "$MANIFEST"' EXIT
db api post /api/2.0/sql/statements --json "$(jq -n --arg w "$WAREHOUSE_ID" --arg r "'$RELEASE_ID'" --arg c "$CATALOG" \
  '{warehouse_id:$w, wait_timeout:"50s", format:"JSON_ARRAY", disposition:"INLINE", statement:("SELECT manifest_json FROM "+$c+".resolution_splink_v4.release_manifests WHERE release_id = "+$r+" ORDER BY created_at DESC LIMIT 1")}')" \
  | jq -er '.result.data_array[0][0]' > "$MANIFEST"
cd "$ROOT"
# Idempotent: re-running with the same manifest returns the earlier import summary.
uv run --project apps/steward python apps/steward/import_release.py \
  --manifest "$MANIFEST" --profile "$PROFILE" --warehouse-id "$WAREHOUSE_ID" --apply
uv run --project apps/steward python apps/steward/import_review_context.py \
  --profile "$PROFILE" --warehouse-id "$WAREHOUSE_ID" --apply
# Golden records, history and unmerge: every record's guest ID, ID history, aliases,
# survivorship rules and carried steward decisions (after the app created its schema).
uv run --project apps/steward python apps/steward/import_identity_context.py \
  --profile "$PROFILE" --warehouse-id "$WAREHOUSE_ID" --apply

step "Sharing Lakebase ownership with the app's service principal"
APP_SP="$(db apps get larkhaven-steward -o json | jq -r '.service_principal_client_id')"
# The review agent calls a UC model service, which needs USE CATALOG as well as the
# schema and EXECUTE grants the bundle already gives. deploy.sh may have created the
# catalog itself, outside the bundle, so grant it here.
db grants update catalog "$CATALOG" --json "{\"changes\":[{\"principal\":\"$APP_SP\",\"add\":[\"USE_CATALOG\"]}]}" >/dev/null
DATABRICKS_CONFIG_PROFILE="$PROFILE" uv run --with 'psycopg[binary]' python apps/steward/regrant_app_principal.py "$APP_SP"

step "Refreshing the explainer with this workspace's release evidence"
if uv run --project apps/identity-presenter python apps/identity-presenter/extract_release_evidence.py \
     --profile "$PROFILE" --warehouse "$WAREHOUSE_ID" --release "$RELEASE_ID" \
   && python3 apps/identity-presenter/sync_presenter.py; then
  (cd "$BUNDLE" && db bundle deploy "${BUNDLE_VARS[@]}")
else
  echo "WARNING: evidence extraction failed; the explainer keeps the evidence committed in the repo." >&2
fi

step "Starting both apps"
(cd "$BUNDLE" && db bundle run steward "${BUNDLE_VARS[@]}" && db bundle run presenter "${BUNDLE_VARS[@]}")

step "Done"
for app in larkhaven-identity-presenter larkhaven-steward; do
  printf '  %-30s %s\n' "$app" "$(db apps get "$app" -o json | jq -r '.url')"
done
