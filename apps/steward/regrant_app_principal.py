"""Hand Lakebase ownership of larkhaven_steward to a shared owner role.

Needed after the app is recreated with a new service principal: schema.sql runs
ALTER TABLE / CREATE INDEX on existing tables, which requires ownership. The
shared NOLOGIN role keeps the operator and the app principal as co-owners.

Usage: DATABRICKS_CONFIG_PROFILE="$PROFILE" uv run --with 'psycopg[binary]' python apps/steward/regrant_app_principal.py <app-sp-client-id>
Environment (optional): DATABRICKS_CONFIG_PROFILE, PGHOST (resolved from LAKEBASE_ENDPOINT when
unset), LAKEBASE_ENDPOINT. The operator is the profile's user.

On a fresh install the app principal created the schema and already owns it, which is the
state this script exists to restore, so it reports that and exits without changes.
"""
import os
import json
import subprocess
import sys

import psycopg

PROFILE = os.environ.get("DATABRICKS_CONFIG_PROFILE", "DEFAULT")
ENDPOINT = os.environ.get("LAKEBASE_ENDPOINT", "projects/larkhaven-steward/branches/production/endpoints/primary")
HOST = os.environ.get("PGHOST") or json.loads(subprocess.check_output(
    ["databricks", "postgres", "get-endpoint", ENDPOINT, "--profile", PROFILE, "-o", "json"]))["status"]["hosts"]["host"]
OPERATOR = json.loads(subprocess.check_output(
    ["databricks", "current-user", "me", "--profile", PROFILE, "-o", "json"]))["userName"]
SP = sys.argv[1]

token = json.loads(subprocess.check_output(
    ["databricks", "postgres", "generate-database-credential", ENDPOINT, "--profile", PROFILE, "-o", "json"]))["token"]
conn = psycopg.connect(host=HOST, dbname="databricks_postgres", user=OPERATOR, password=token, sslmode="require")
owner = conn.execute("SELECT nspowner::regrole::text FROM pg_namespace WHERE nspname='larkhaven_steward'").fetchone()
owner = owner[0].strip('"') if owner else None
if owner == SP:
    print(f"larkhaven_steward is owned by the app principal {SP} (fresh install); nothing to hand over")
    print(conn.execute("SELECT status, count(*) FROM larkhaven_steward.review_cases GROUP BY 1").fetchall())
    sys.exit(0)
with conn.transaction():
    conn.execute("DO $$BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='larkhaven_steward_owner') "
                 "THEN CREATE ROLE larkhaven_steward_owner NOLOGIN; END IF; END$$")
    conn.execute(f'GRANT larkhaven_steward_owner TO "{OPERATOR}"')
    conn.execute(f'GRANT larkhaven_steward_owner TO "{SP}"')
    conn.execute("ALTER SCHEMA larkhaven_steward OWNER TO larkhaven_steward_owner")
    for (table,) in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname='larkhaven_steward'").fetchall():
        conn.execute(f'ALTER TABLE larkhaven_steward."{table}" OWNER TO larkhaven_steward_owner')
    for (seq,) in conn.execute("SELECT sequencename FROM pg_sequences WHERE schemaname='larkhaven_steward'").fetchall():
        conn.execute(f'ALTER SEQUENCE larkhaven_steward."{seq}" OWNER TO larkhaven_steward_owner')
print(conn.execute("SELECT tableowner, count(*) FROM pg_tables WHERE schemaname='larkhaven_steward' GROUP BY 1").fetchall())
print(conn.execute("SELECT status, count(*) FROM larkhaven_steward.review_cases GROUP BY 1").fetchall())
