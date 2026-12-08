CREATE SCHEMA IF NOT EXISTS larkhaven_steward;

CREATE TABLE IF NOT EXISTS larkhaven_steward.review_cases (
  case_id TEXT PRIMARY KEY,
  source_run_id TEXT NOT NULL,
  version BIGINT NOT NULL CHECK (version > 0),
  status TEXT NOT NULL DEFAULT 'REVIEW' CHECK (status IN ('REVIEW','RESOLVED','DEFERRED')),
  payload JSONB NOT NULL,
  search_text TEXT NOT NULL,
  pipeline_confidence DOUBLE PRECISION,
  imported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS review_queue_age ON larkhaven_steward.review_cases(status, imported_at, case_id);

CREATE TABLE IF NOT EXISTS larkhaven_steward.proposals (
  proposal_id TEXT PRIMARY KEY,
  case_id TEXT NOT NULL REFERENCES larkhaven_steward.review_cases(case_id),
  payload JSONB NOT NULL,
  confirmation_digest TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS larkhaven_steward.decisions (
  decision_id TEXT PRIMARY KEY,
  request_id TEXT UNIQUE NOT NULL,
  proposal_id TEXT UNIQUE NOT NULL REFERENCES larkhaven_steward.proposals(proposal_id),
  case_id TEXT NOT NULL REFERENCES larkhaven_steward.review_cases(case_id),
  actor TEXT NOT NULL,
  mode TEXT NOT NULL CHECK (mode IN ('manual','confirm','auto')),
  payload JSONB NOT NULL,
  previous_groups JSONB NOT NULL,
  applied_case_version BIGINT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS larkhaven_steward.outbox (
  event_id TEXT PRIMARY KEY REFERENCES larkhaven_steward.decisions(decision_id),
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  published_at TIMESTAMPTZ,
  attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT
);

CREATE TABLE IF NOT EXISTS larkhaven_steward.agent_runs (
  run_id TEXT PRIMARY KEY,
  case_id TEXT NOT NULL REFERENCES larkhaven_steward.review_cases(case_id),
  actor TEXT NOT NULL,
  mode TEXT NOT NULL CHECK (mode IN ('confirm','auto')),
  status TEXT NOT NULL CHECK (status IN ('QUEUED','RUNNING','COMPLETED','FAILED')),
  trace_id TEXT,
  error_code TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS larkhaven_steward.agent_events (
  sequence BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES larkhaven_steward.agent_runs(run_id),
  event_type TEXT NOT NULL,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS agent_event_cursor ON larkhaven_steward.agent_events(run_id, sequence);

-- Additive migrations preserve existing requests and review history.
ALTER TABLE larkhaven_steward.agent_runs ADD COLUMN IF NOT EXISTS request_id TEXT;
ALTER TABLE larkhaven_steward.agent_runs ADD COLUMN IF NOT EXISTS case_snapshot JSONB;
ALTER TABLE larkhaven_steward.agent_runs ADD COLUMN IF NOT EXISTS message TEXT;
ALTER TABLE larkhaven_steward.agent_runs ADD COLUMN IF NOT EXISTS proposal_id TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS agent_request_idempotency
  ON larkhaven_steward.agent_runs(actor, request_id) WHERE request_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS agent_queue ON larkhaven_steward.agent_runs(status, created_at);

-- Imported case payload, kept so a demo reset can restore it exactly.
ALTER TABLE larkhaven_steward.review_cases ADD COLUMN IF NOT EXISTS baseline_payload JSONB;

CREATE TABLE IF NOT EXISTS larkhaven_steward.import_batches (
  source_run_id TEXT PRIMARY KEY,
  content_digest TEXT NOT NULL,
  release_manifest JSONB NOT NULL,
  summary JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Golden-field survivorship: tracks which source record was chosen for each field
-- in each resulting guest (steward-identified customer).
CREATE TABLE IF NOT EXISTS larkhaven_steward.reviewed_golden_fields (
  decision_id TEXT NOT NULL REFERENCES larkhaven_steward.decisions(decision_id),
  case_id TEXT NOT NULL REFERENCES larkhaven_steward.review_cases(case_id),
  source_run_id TEXT NOT NULL,
  applied_case_version BIGINT NOT NULL,
  guest_identity TEXT NOT NULL,  -- steward-<digest> customer_id
  field_name TEXT NOT NULL,  -- e.g., 'name', 'email', 'date_of_birth'
  chosen_record_key TEXT NOT NULL,  -- which source record the value comes from
  field_value TEXT NOT NULL,  -- the actual value chosen
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (decision_id, guest_identity, field_name)
);

-- Release reconciliation (import_release.py --replace-release). Exactly one
-- active release; a replaced release keeps its ledger row, marked inactive.
ALTER TABLE larkhaven_steward.import_batches ADD COLUMN IF NOT EXISTS active BOOLEAN NOT NULL DEFAULT true;
ALTER TABLE larkhaven_steward.import_batches ADD COLUMN IF NOT EXISTS superseded_at TIMESTAMPTZ;
ALTER TABLE larkhaven_steward.import_batches ADD COLUMN IF NOT EXISTS superseded_by_run_id TEXT;
ALTER TABLE larkhaven_steward.import_batches ADD COLUMN IF NOT EXISTS replaces_run_id TEXT;
ALTER TABLE larkhaven_steward.import_batches ADD COLUMN IF NOT EXISTS archive_id TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS one_active_release
  ON larkhaven_steward.import_batches (active) WHERE active;

-- One batch per replaced release: the prior ledger row plus the row count and
-- content digest of every archived table, proven equal to the live rows.
CREATE TABLE IF NOT EXISTS larkhaven_steward.release_archives (
  archive_id TEXT PRIMARY KEY,
  source_run_id TEXT NOT NULL UNIQUE,
  superseded_by_run_id TEXT NOT NULL,
  prior_ledger JSONB NOT NULL,
  row_counts JSONB NOT NULL,
  row_digests JSONB NOT NULL,
  archived_by TEXT NOT NULL DEFAULT current_user,
  archived_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Every archived row, verbatim (to_jsonb of the live row), so later additive
-- migrations never break the archive. Query with row_data->>'column'.
CREATE TABLE IF NOT EXISTS larkhaven_steward.release_archive_rows (
  archive_id TEXT NOT NULL REFERENCES larkhaven_steward.release_archives(archive_id),
  table_name TEXT NOT NULL CHECK (table_name IN ('review_cases','proposals','decisions','outbox',
    'reviewed_golden_fields','agent_runs','agent_events')),
  row_key TEXT NOT NULL,
  row_data JSONB NOT NULL,
  PRIMARY KEY (archive_id, table_name, row_key)
);
CREATE INDEX IF NOT EXISTS release_archive_rows_case
  ON larkhaven_steward.release_archive_rows ((row_data->>'case_id'));

-- Queue ordering by score for larger releases.
CREATE INDEX IF NOT EXISTS review_queue_confidence
  ON larkhaven_steward.review_cases(status, pipeline_confidence DESC NULLS LAST, case_id);

-- Why each case is in review: release metadata derived read-only from the
-- resolver's frozen tables by import_review_context.py (graph-withheld links and
-- reason codes for queue tags). Not case state: reset and decisions leave it alone,
-- and it is keyed by release so a replaced release keeps its own rows.
CREATE TABLE IF NOT EXISTS larkhaven_steward.case_review_context (
  source_run_id TEXT NOT NULL,
  case_id TEXT NOT NULL,
  graph_links JSONB NOT NULL DEFAULT '[]'::jsonb,
  reason_codes JSONB NOT NULL DEFAULT '[]'::jsonb,
  provenance JSONB NOT NULL,
  derived_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (source_run_id, case_id)
);

-- Release identity context, written by import_identity_context.py from the
-- resolver's release tables. Release metadata, not case state: reset and decisions
-- leave it alone, and every table is keyed by release so a replaced release keeps
-- its rows. Golden records, history and unmerge read from here plus decisions.
--
-- Every source record of the release with its resolver guest ID and, when it sits
-- in a steward case, that case. ``carried`` holds the steward decision an earlier
-- release made about the record when the resolver kept it (STEWARD_CONFIRMED).
CREATE TABLE IF NOT EXISTS larkhaven_steward.release_guest_records (
  source_run_id TEXT NOT NULL,
  record_key TEXT NOT NULL,
  customer_id TEXT NOT NULL,
  case_id TEXT,
  record JSONB NOT NULL,
  search_text TEXT NOT NULL,
  carried JSONB,
  PRIMARY KEY (source_run_id, record_key)
);
CREATE INDEX IF NOT EXISTS release_guest_records_guest
  ON larkhaven_steward.release_guest_records (source_run_id, customer_id);
CREATE INDEX IF NOT EXISTS release_guest_records_case
  ON larkhaven_steward.release_guest_records (source_run_id, case_id) WHERE case_id IS NOT NULL;
-- When the resolver first issued each guest ID (customer_id_registry).
CREATE TABLE IF NOT EXISTS larkhaven_steward.release_guest_ids (
  source_run_id TEXT NOT NULL,
  customer_id TEXT NOT NULL,
  created_at TIMESTAMPTZ,
  PRIMARY KEY (source_run_id, customer_id)
);
-- Resolver identity history (SCD2 identity_history): record -> guest per release.
CREATE TABLE IF NOT EXISTS larkhaven_steward.release_identity_history (
  source_run_id TEXT NOT NULL,
  record_key TEXT NOT NULL,
  customer_id TEXT NOT NULL,
  release_id TEXT NOT NULL,
  valid_from TIMESTAMPTZ NOT NULL,
  valid_to TIMESTAMPTZ,
  PRIMARY KEY (source_run_id, record_key, customer_id, valid_from)
);
CREATE INDEX IF NOT EXISTS release_identity_history_guest
  ON larkhaven_steward.release_identity_history (source_run_id, customer_id);
-- Retired guest IDs and the guest they redirect to (resolver and carried steward aliases).
CREATE TABLE IF NOT EXISTS larkhaven_steward.release_guest_aliases (
  source_run_id TEXT NOT NULL,
  retired_customer_id TEXT NOT NULL,
  surviving_customer_id TEXT NOT NULL,
  release_id TEXT NOT NULL,
  origin TEXT NOT NULL CHECK (origin IN ('resolver','steward')),
  detail JSONB,
  PRIMARY KEY (source_run_id, retired_customer_id, release_id)
);
-- Golden-field choices a steward made in an earlier release that the resolver kept.
CREATE TABLE IF NOT EXISTS larkhaven_steward.release_guest_pins (
  source_run_id TEXT NOT NULL,
  customer_id TEXT NOT NULL,
  field_name TEXT NOT NULL,
  record_key TEXT NOT NULL,
  detail JSONB,
  PRIMARY KEY (source_run_id, customer_id, field_name)
);
-- The release's survivorship rules (field -> priority|recent) and source priorities.
CREATE TABLE IF NOT EXISTS larkhaven_steward.release_identity_config (
  source_run_id TEXT PRIMARY KEY,
  rules JSONB NOT NULL,
  priorities JSONB NOT NULL,
  provenance JSONB NOT NULL,
  imported_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Tables created by this principal join the shared owner role, so the operator
-- and the app principal stay co-owners (see regrant_app_principal.py).
DO $$
DECLARE t record;
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'larkhaven_steward_owner')
     AND pg_has_role(current_user, 'larkhaven_steward_owner', 'MEMBER') THEN
    FOR t IN SELECT tablename FROM pg_tables
             WHERE schemaname = 'larkhaven_steward' AND tableowner = current_user LOOP
      EXECUTE format('ALTER TABLE larkhaven_steward.%I OWNER TO larkhaven_steward_owner', t.tablename);
    END LOOP;
  END IF;
END $$;
