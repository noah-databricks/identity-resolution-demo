#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
runner="${repo_root}/snowflake/bin/snow.sh"

"${runner}" sql --filename "${repo_root}/snowflake/sql/00_bootstrap.sql"
"${runner}" sql --filename "${repo_root}/snowflake/sql/02_source_tables.sql"
"${runner}" sql --filename "${repo_root}/snowflake/sql/04_validate.sql"

