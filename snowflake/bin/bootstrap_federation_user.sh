#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
temp_dir="$(mktemp -d)"
trap 'rm -rf "${temp_dir}"' EXIT

private_key="${temp_dir}/snowflake_service_key.p8"
public_key="${temp_dir}/snowflake_service_key.pub"

openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "${private_key}" >/dev/null 2>&1
openssl pkcs8 -topk8 -inform PEM -outform PEM -nocrypt -in "${private_key}" -out "${private_key}.pkcs8"
mv "${private_key}.pkcs8" "${private_key}"
openssl pkey -in "${private_key}" -pubout -out "${public_key}"

public_key_body="$(awk 'BEGIN{ORS=""} !/BEGIN PUBLIC KEY|END PUBLIC KEY/ {print}' "${public_key}")"

"${repo_root}/snowflake/bin/snow.sh" sql --query "
USE ROLE ACCOUNTADMIN;
CREATE USER IF NOT EXISTS DATABRICKS_FEDERATION_SVC
  TYPE=SERVICE
  DEFAULT_ROLE=LARKHAVEN_DATABRICKS_READER
  DEFAULT_WAREHOUSE=LARKHAVEN_DEMO_WH
  RSA_PUBLIC_KEY='${public_key_body}'
  COMMENT='Key-pair service principal for Databricks Snowflake federation';
ALTER USER DATABRICKS_FEDERATION_SVC SET RSA_PUBLIC_KEY='${public_key_body}';
GRANT ROLE LARKHAVEN_DATABRICKS_READER TO USER DATABRICKS_FEDERATION_SVC;
GRANT ROLE LARKHAVEN_SOURCE_OWNER TO USER DATABRICKS_FEDERATION_SVC;"

databricks secrets create-scope larkhaven-snowflake \
  --profile <profile> >/dev/null 2>&1 || true
awk 'BEGIN{ORS=""} !/BEGIN PRIVATE KEY|END PRIVATE KEY/ {print}' "${private_key}" | \
  databricks secrets put-secret larkhaven-snowflake private-key-pkcs8 \
    --profile <profile> >/dev/null

echo "Federation service user configured; private key stored in Databricks secret scope."

