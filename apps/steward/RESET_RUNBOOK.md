# Demo reset

`reset_demo.py` returns the demo to the baseline of the active imported release
(the `import_batches` row with `active = true`; today `splink-v4-rc1-bundle`). After
`import_release.py --replace-release --apply` the active release is the new one,
so reset returns to the new release's imported cases. It is dry-run by default and
idempotent. The release manifest comes from the active ledger row; `--manifest`
is optional and refused unless it is the active release.

```bash
# from the repository root
uv run --project apps/steward python apps/steward/reset_demo.py \
  --profile <profile> --warehouse-id <warehouse-id>          # dry-run
uv run --project apps/steward python apps/steward/reset_demo.py \
  --profile <profile> --warehouse-id <warehouse-id> --apply  # reset
```

It connects to Lakebase as the profile's user (a member of `larkhaven_steward_owner`).

## What it does

Lakebase, in one transaction under the publication advisory lock:

1. Rebuilds each case's imported payload: the stored `baseline_payload`, or for
   older rows the first decision's `previous_groups` at version 1 with no golden
   fields.
2. Recomputes the import fingerprint from those payloads and aborts unless it
   equals the fingerprint in `import_batches` (so a reset can only restore the
   exact imported release).
3. With `--apply`: deletes agent events, agent runs, golden-field rows, outbox,
   decisions and proposals; writes the baseline payload back at version 1 and
   status `REVIEW`; verifies the written payloads before committing.

Gold, after the Lakebase commit (`--apply` only):

4. Deletes this release's rows from `gold.steward_decision_events`.
5. Republishes `reviewed_customer_identity_links` and `reviewed_customer_profiles`
   from the now empty outbox.

Never touched: `import_batches`, `release_archives`, `release_archive_rows`, `case_review_context`
(release metadata from `import_review_context.py`), resolver Gold tables, truth/evaluation tables,
MLflow traces, Snowflake.

## Expected baseline (splink-v4-rc1-bundle, verified 26 September 2026)

`REQUIRES_REVIEW` is 6,012 imported-case records (`review_scope = STEWARD_QUEUE`)
plus 426 records of the 8 deferred oversized cases (`review_scope = DEFERRED_OVERSIZED`,
`deferred_case_key` set). Before the deferred fix the split was 144,635 / 6,012.

```
lakebase_after: review_cases_by_status {"REVIEW": 577}, cases_not_at_version_1 0,
  proposals 0, decisions 0, outbox 0, reviewed_golden_fields 0, agent_runs 0, agent_events 0
gold_after: reviewed_links_by_status {"PIPELINE_RESOLVED": 144209, "REQUIRES_REVIEW": 6438},
  steward_decision_events 0, reviewed_profile_fields 0
baseline_fingerprint: computed == import_ledger == 2e92e51be70bd0443175f52a28c73525cbd102024ae8ffe9bd99909e3d1adfbb
```

The archived `demo-hybrid-v2-3` baseline was 211 cases, 148,738 / 1,262, fingerprint
`5f3139c9…423ce1`.

If Gold publication fails after the Lakebase step, re-run `--apply`; both steps
are safe to repeat.
