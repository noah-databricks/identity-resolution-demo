# Load a released resolver into the operational app

The pinned `demo-hybrid-v2-3` release is imported (211 cases, 1,262 records;
release job `306060156836139` SUCCESS). Import is an operator-run command, not an
app endpoint or an agent tool. Importing a new release is one command (dry-run
first, then the same command with `--apply`):

```sh
uv run --project apps/steward python apps/steward/import_release.py \
  --manifest <release-manifest.json> \
  --profile <profile> --warehouse-id <warehouse-id> [--apply]
```

Live check (24 September 2026): the dry-run of `apps/steward/release-manifest.json`
returned 211 cases, 298 review pairs, 0 cross-component and 0 unscoped REVIEW
pairs, and fingerprint `5f3139c9…423ce1`, identical to the import ledger.

## Input contract

The backend handoff supplies a successful release job run, its `resolution_run_id`,
and three regular Delta snapshots in one resolver schema, `larkhaven_identity_demo.resolution`
or a sibling `larkhaven_identity_demo.resolution_<name>` (for example
`resolution_splink_v4`); all three must come from the same schema:

- `operational_source_snapshot`: columns in `import_release.SOURCE_COLUMNS`.
- `operational_mapping_snapshot`: columns in `import_release.MAPPING_COLUMNS`.
- `operational_review_evidence_snapshot`: columns in `import_release.DECISION_COLUMNS`.

The snapshots must be created from the same released state, not refreshed live
views. Record their exact Delta versions and row counts. Counts for mapping and
decisions refer to the selected resolution run; sources contain that run's entire
source population. Retain those versions until import and validation finish.
No hidden evaluation or truth metadata belongs in these exports.

Probabilistic (Splink) releases may add evidence columns to the review evidence
snapshot; see "Probabilistic evidence columns" in `RESOLVER_CONTRACT.md`.

Manifest shape (replace every placeholder with the real handoff; an optional
`metadata` object of text or numbers, for example `{"resolver": "splink",
"generator_version": "v4.1"}`, is allowed and shown in the app header tooltip):

```json
{
  "source_run_id": "RELEASED_RESOLUTION_RUN_ID",
  "release_job_run_id": 123,
  "snapshots": {
    "sources": {
      "table": "larkhaven_identity_demo.resolution.operational_source_snapshot",
      "version": 0,
      "row_count": 150000
    },
    "mappings": {
      "table": "larkhaven_identity_demo.resolution.operational_mapping_snapshot",
      "version": 0,
      "row_count": 150000
    },
    "decisions": {
      "table": "larkhaven_identity_demo.resolution.operational_review_evidence_snapshot",
      "version": 0,
      "row_count": 123
    }
  }
}
```

## Dry-run

From the repository root:

```sh
uv run --project apps/steward python apps/steward/import_release.py \
  --manifest /absolute/path/release-manifest.json \
  --profile <profile> \
  --warehouse-id <warehouse-id>
```

Dry-run reads the pinned data and prepares every review case, but writes nothing
to Lakebase and does not claim the release has passed. Console output contains
counts and a fingerprint, not source records or evidence text.

Before any row is read, a preflight proves each pinned snapshot: `DESCRIBE DETAIL`
must report a Delta table, the declared version must be in `DESCRIBE HISTORY`, the
schema at that version (read with `SELECT * ... VERSION AS OF n LIMIT 0`, which
returns column names and no rows) must contain every required column and no
truth-like column (`truth`, `scenario`, `expected_`, `corruption`, `clerical`,
`ground_`, `person_id`, `label` and similar), and `count(*)` at that version (for
mappings and decisions, for this run) must equal the manifest. Any failure refuses
the release in dry-run and apply. The dry-run output includes the preflight
report (`evidence_profile` is `rule_features` or `splink`).

Checks include full source/mapping coverage, duplicate keys/pairs, run agreement,
required DOB provenance, finite numeric evidence, and consistent repeated decision
reads. SQL selects explicit fields, preserves null values and pages by record/pair
key. A count mismatch or truncated response aborts preparation.

Case scope is the resolver's quarantined components (`cluster_requires_review`),
closed over existing customer memberships and provisional components. A REVIEW
pair from a quarantined component into another component joins both components
into one case, one hop per pair (never a transitive closure over unquarantined
REVIEW edges); the summary reports these as `cross_component_review_pairs`.
REVIEW pairs that touch no quarantined component are counted as
`unscoped_review_pairs` and stay resolver candidates. REJECT and AUTO_MATCH pairs
inside a case remain as evidence. Defaults are 50 records / 1,225 internal pairs
per case. Oversized components are reported in dry-run and block apply; they are
never silently truncated.

## Apply

1. Deploy the app first so its principal runs the additive `schema.sql` migrations.
2. Re-run the dry-run command with `--apply`. It requires a SUCCESS state from the
   release job and connects to Lakebase as the profile's user.

All review cases and the import ledger commit in one transaction under an import
advisory lock. A repeated run+manifest+content digest returns the prior summary
without changing memberships, proposals or review history. Changed content for
the same run is rejected. Without `--replace-release`, a queue that already holds
cases is refused; use the replacement below.

This tool cannot trigger the resolver, write Unity Catalog, publish Gold, or query
truth/evaluation. It uses the operator's Databricks profile and existing Lakebase
OAuth connection pool. Do not attach these import permissions to the review agent.

## After apply

Reload the app, make one decision, publish (`publish_reviews.py`), then
`reset_demo.py --apply` to return to the baseline.

## Replace the active release

To swap the active release (today `demo-hybrid-v2-3`) for a new one, for example
the Splink v4 release in `larkhaven_identity_demo.resolution_splink_v4`, from the
repository root:

```sh
# 1. Dry-run: preflight, full case preparation, archive plan, Gold plan. Writes nothing.
uv run --project apps/steward python apps/steward/import_release.py --replace-release \
  --manifest /absolute/path/to/splink-v4-release-manifest.json \
  --profile <profile> --warehouse-id <warehouse-id>

# 2. Apply: the same command with --apply.
uv run --project apps/steward python apps/steward/import_release.py --replace-release \
  --manifest /absolute/path/to/splink-v4-release-manifest.json \
  --profile <profile> --warehouse-id <warehouse-id> --apply

# 3. Confirm the new baseline (dry-run; defaults to the active release).
uv run --project apps/steward python apps/steward/reset_demo.py \
  --profile <profile> --warehouse-id <warehouse-id>

# 4. Derive why each case is in review (graph-withheld links, queue tags) from the
#    release's frozen tables; dry-run without --apply. Needs the app deployed first
#    (schema.sql creates case_review_context). Safe to re-run.
uv run --project apps/steward python apps/steward/import_review_context.py \
  --profile <profile> --warehouse-id <warehouse-id> --apply
```

Read the dry-run before applying: `lakebase.outcome` must be `would_replace`,
`lakebase.archive_plan.row_counts` lists what will be archived, `oversized_components`
must be 0, `preflight.projected_null_columns` lists hybrid-only features the new
resolver does not supply (shown as not supplied in the app), and `gold_plan` shows
the rows the first publication will write.

`--apply` additionally requires the release job run to be SUCCESS and no agent
review to be queued or running. In one Lakebase transaction, under the import and
publication advisory locks and with the seven review tables locked against writes
(the app keeps serving reads), it:

1. Writes one `release_archives` row (id `archive-<digest>`, deterministic for the
   prior release, its ledger digest and the new release) holding the prior ledger
   row and the row count and content digest of each archived table.
2. Copies every row of `review_cases`, `proposals`, `decisions`, `outbox`,
   `reviewed_golden_fields`, `agent_runs` and `agent_events` verbatim
   (`to_jsonb`) into `release_archive_rows`, and proves each table's archived
   count and digest equal the live rows.
3. Deletes those live rows (each delete count must equal the plan).
4. Marks the prior `import_batches` row `active = false` with `superseded_at`,
   `superseded_by_run_id` and `archive_id`.
5. Inserts the new cases (with `baseline_payload`) and the new ledger row
   (`active = true`, `replaces_run_id`). A unique index allows one active release.

Any failure rolls all of it back. Re-running the same command is a no-op
(`already_active`); changed content for the same run is refused; an archived
release cannot be re-activated. Nothing is deleted without being archived first.

Gold is rebased right after the Lakebase commit by the same command:
`publish_reviews.publish` runs for the new manifest. It rebuilds
`gold.reviewed_customer_identity_links` with `CREATE OR REPLACE` from the new
release's pinned mapping and source snapshots (`VERSION AS OF`), left-joined only
to steward events whose `source_run_id` is the new run (none yet), after checking
the row count equals the manifest's mapping `row_count`. It recreates
`gold.reviewed_customer_profiles` from the new release's decisions (empty). Prior
rows in `gold.steward_decision_events` stay as history; they no longer join. If
the Gold step fails, re-run the `--apply` command (the Lakebase step replays) or
`publish_reviews.py --apply`. Publishing an archived release is refused, so Gold
cannot be overwritten with the old mapping. `reset_demo.py` and
`publish_reviews.py` default to the active ledger manifest, so after replacement
they operate on the new release with no `--manifest`.

Audit queries (Lakebase, as the operator):

```sql
SELECT archive_id, source_run_id, superseded_by_run_id, row_counts, archived_by, archived_at
  FROM larkhaven_steward.release_archives;
SELECT row_data->>'decision_id', row_data->>'case_id', row_data->>'actor', row_data->>'mode',
       row_data->'payload'->'proposal'->>'action'
  FROM larkhaven_steward.release_archive_rows WHERE table_name = 'decisions';
SELECT source_run_id, active, superseded_by_run_id, replaces_run_id, archive_id
  FROM larkhaven_steward.import_batches ORDER BY created_at;
```

Live check (24 September 2026, after deploying the reconciliation schema): the
`--replace-release` dry-run of `apps/steward/release-manifest.json` passed
preflight (profile `rule_features`), returned `already_active` (the stored content
digest matched), an archive plan of 211 cases and 0 of everything else, and a Gold
plan of 150,000 projected rows matching the manifest.
