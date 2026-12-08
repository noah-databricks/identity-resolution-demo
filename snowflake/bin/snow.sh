#!/usr/bin/env bash
set -euo pipefail

token="$(security find-generic-password -w -a <SNOWFLAKE_USER> -s larkhaven-demo-snowflake-pat)"
if [[ -z "${token}" ]]; then
  echo "Snowflake PAT is missing from the macOS keychain" >&2
  exit 1
fi

export SNOWFLAKE_TOKEN="${token}"
exec snow "$@" --connection larkhaven_demo
