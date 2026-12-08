"""--replace-release against a real (local, throwaway) PostgreSQL with schema.sql.

No Lakebase or Databricks access. Covers archive completeness and auditability,
atomic rollback, idempotent re-runs, refusal cases, reset rebinding and the
publication guard for archived releases.
"""
from uuid import uuid4

import pytest

import import_store
import splink_fixture as fx
from domain import InvalidDecision, Proposal
from import_release import SPECS, ReleaseManifest
from import_store import import_prepared, replace_release
from publish_reviews import publish
from reset_demo import active_manifest, reset_lakebase
from store import ReviewStore
from test_reset_demo import imported

PRIOR_MANIFEST = {'source_run_id': 'run', 'release_job_run_id': 123,
    'snapshots': {key: {'table': 'larkhaven_identity_demo.resolution.' + value[0], 'version': 0,
                        'row_count': 4} for key, value in SPECS.items()}}
ACTOR = 'steward@example.com'


def one(pool, sql, params=()):
    with pool.connection() as conn:
        return conn.execute(sql, params).fetchone()


def counts(pool):
    with pool.connection() as conn:
        return {t: conn.execute(f'SELECT count(*) FROM larkhaven_steward.{t}').fetchone()[0]
                for t in ('review_cases', 'proposals', 'decisions', 'outbox', 'reviewed_golden_fields',
                          'agent_runs', 'agent_events', 'release_archives', 'release_archive_rows',
                          'import_batches')}


def decide(pool, case_id):
    store = ReviewStore(pool)
    case = store.get_case(case_id)
    keys = tuple(sorted(r.record_key for r in case.records))
    proposal = Proposal(str(uuid4()), case.case_id, case.version, case.fingerprint, 'MERGE', (keys,),
                        'Same guest', (), 'human', ACTOR, golden_fields=({'name': keys[0]},))
    store.propose(proposal)
    return store.apply(proposal.proposal_id, request_id=str(uuid4()), actor=ACTOR, mode='manual',
                       confirmed_digest=proposal.confirmation_digest)


def agent_run(pool, case_id, status='COMPLETED'):
    run_id = str(uuid4())
    with pool.connection() as conn:
        conn.execute("INSERT INTO larkhaven_steward.agent_runs (run_id,case_id,actor,mode,status) "
                     "VALUES (%s,%s,%s,'confirm',%s)", (run_id, case_id, ACTOR, status))
        conn.execute("INSERT INTO larkhaven_steward.agent_events (run_id,event_type,payload) "
                     "VALUES (%s,'queued','{\"mode\":\"confirm\"}')", (run_id,))


@pytest.fixture
def populated(steward_db):
    """Prior release imported, one decision with golden fields, one agent run."""
    prior, _ = imported()
    import_prepared(steward_db, prior, release_manifest=PRIOR_MANIFEST)
    decide(steward_db, prior.cases[0].case_id)
    agent_run(steward_db, prior.cases[1].case_id)
    return steward_db, prior


def test_dry_run_reports_archive_plan_and_writes_nothing(populated):
    pool, prior = populated
    before = counts(pool)
    result = replace_release(pool, fx.prepared(), release_manifest=fx.manifest())
    assert result['outcome'] == 'would_replace'
    assert result['active_release'] == 'run' and result['new_release'] == fx.RUN
    assert result['archive_plan']['row_counts'] == {
        'review_cases': 2, 'proposals': 1, 'decisions': 1, 'outbox': 1,
        'reviewed_golden_fields': 1, 'agent_runs': 1, 'agent_events': 1}
    assert result['archive_plan']['unpublished_outbox_events'] == 1
    assert counts(pool) == before


def test_apply_archives_everything_and_imports_new_release(populated):
    pool, prior = populated
    live = replace_release(pool, fx.prepared(), release_manifest=fx.manifest())['archive_plan']
    result = replace_release(pool, fx.prepared(), release_manifest=fx.manifest(), apply=True)
    assert result['outcome'] == 'replaced'
    after = counts(pool)
    assert after['review_cases'] == 3
    assert all(after[t] == 0 for t in ('proposals', 'decisions', 'outbox', 'reviewed_golden_fields',
                                       'agent_runs', 'agent_events'))
    assert after['release_archives'] == 1 and after['release_archive_rows'] == 8
    archive = one(pool, 'SELECT archive_id,source_run_id,superseded_by_run_id,row_counts,row_digests,'
                        "prior_ledger->>'content_digest' FROM larkhaven_steward.release_archives")
    assert archive[:3] == (result['archive_id'], 'run', fx.RUN)
    assert archive[3] == live['row_counts'] and archive[4] == live['row_digests']
    # Ledger: prior inactive and pointing at the archive; new release is the only active one.
    with pool.connection() as conn:
        ledger = {r[0]: r[1:] for r in conn.execute(
            'SELECT source_run_id,active,archive_id,superseded_by_run_id,replaces_run_id '
            'FROM larkhaven_steward.import_batches').fetchall()}
    assert ledger['run'] == (False, result['archive_id'], fx.RUN, None)
    assert ledger[fx.RUN] == (True, None, None, 'run')
    # Archived rows are queryable: the decision and its golden-field choice survive verbatim.
    decision = one(pool, "SELECT row_data->>'actor', row_data->>'mode', row_data->>'case_id' "
                         "FROM larkhaven_steward.release_archive_rows WHERE table_name='decisions'")
    assert decision == (ACTOR, 'manual', prior.cases[0].case_id)
    golden = one(pool, "SELECT row_data->>'field_name' FROM larkhaven_steward.release_archive_rows "
                       "WHERE table_name='reviewed_golden_fields'")
    assert golden == ('name',)
    # Every new case carries its baseline for reset.
    assert one(pool, 'SELECT count(*) FROM larkhaven_steward.review_cases '
                     'WHERE baseline_payload = payload AND source_run_id=%s', (fx.RUN,)) == (3,)


def test_rerun_is_idempotent(populated):
    pool, _ = populated
    replace_release(pool, fx.prepared(), release_manifest=fx.manifest(), apply=True)
    before = counts(pool)
    again = replace_release(pool, fx.prepared(), release_manifest=fx.manifest(), apply=True)
    assert again['outcome'] == 'already_active' and again['replayed'] is True
    assert counts(pool) == before


def test_changed_content_for_active_run_refused(populated):
    pool, _ = populated
    replace_release(pool, fx.prepared(), release_manifest=fx.manifest(), apply=True)
    with pytest.raises(InvalidDecision, match='different content'):
        replace_release(pool, fx.prepared(cases=2), release_manifest=fx.manifest(cases=2), apply=True)


def test_archived_release_cannot_be_reactivated(populated):
    pool, prior = populated
    replace_release(pool, fx.prepared(), release_manifest=fx.manifest(), apply=True)
    with pytest.raises(InvalidDecision, match='archived'):
        replace_release(pool, prior, release_manifest=PRIOR_MANIFEST, apply=True)
    with pytest.raises(InvalidDecision, match='archived'):
        import_prepared(pool, prior, release_manifest=PRIOR_MANIFEST)


def test_in_flight_agent_run_refuses_without_changes(populated):
    pool, prior = populated
    agent_run(pool, prior.cases[0].case_id, status='RUNNING')
    before = counts(pool)
    with pytest.raises(InvalidDecision, match='queued or running'):
        replace_release(pool, fx.prepared(), release_manifest=fx.manifest(), apply=True)
    assert counts(pool) == before


def test_failure_after_archive_rolls_everything_back(populated, monkeypatch):
    pool, _ = populated
    before = counts(pool)

    def fail(conn, prepared):
        raise RuntimeError('storage failure')
    monkeypatch.setattr(import_store, 'insert_cases', fail)
    with pytest.raises(RuntimeError):
        replace_release(pool, fx.prepared(), release_manifest=fx.manifest(), apply=True)
    assert counts(pool) == before
    assert one(pool, 'SELECT active FROM larkhaven_steward.import_batches WHERE source_run_id=%s',
               ('run',)) == (True,)


def test_first_load_refers_to_replace_release(populated):
    pool, _ = populated
    with pytest.raises(InvalidDecision, match='--replace-release'):
        import_prepared(pool, fx.prepared(), release_manifest=fx.manifest())


def test_replace_into_empty_ledger_imports(steward_db):
    assert replace_release(steward_db, fx.prepared(), release_manifest=fx.manifest())['outcome'] == 'would_import'
    assert replace_release(steward_db, fx.prepared(), release_manifest=fx.manifest(),
                           apply=True)['outcome'] == 'imported'
    assert counts(steward_db)['review_cases'] == 3


def test_reset_returns_to_the_new_release_baseline(populated):
    pool, _ = populated
    new = fx.prepared()
    replace_release(pool, new, release_manifest=fx.manifest(), apply=True)
    decide(pool, new.cases[0].case_id)
    archived_before = counts(pool)['release_archive_rows']
    _, after, fingerprint = reset_lakebase(pool, apply=True)
    assert fingerprint['computed'] == fingerprint['import_ledger'] == new.fingerprint
    assert after['review_cases_by_status'] == {'REVIEW': 3}
    assert after['case_release_ids'] == [fx.RUN]
    assert after['decisions'] == 0 and after['reviewed_golden_fields'] == 0
    assert counts(pool)['release_archive_rows'] == archived_before
    assert active_manifest(pool).source_run_id == fx.RUN


def test_reset_refuses_a_manifest_for_the_archived_release(populated):
    pool, _ = populated
    replace_release(pool, fx.prepared(), release_manifest=fx.manifest(), apply=True)
    with pytest.raises(ValueError, match='not the active release'):
        active_manifest(pool, ReleaseManifest.parse(PRIOR_MANIFEST))


def test_publication_refuses_archived_release(populated):
    pool, _ = populated
    replace_release(pool, fx.prepared(), release_manifest=fx.manifest(), apply=True)
    with pytest.raises(ValueError, match='archived'):
        publish(pool, None, ReleaseManifest.parse(PRIOR_MANIFEST))
    # The active release still dry-runs: its (empty) outbox is ready to rebase Gold.
    summary = publish(pool, None, ReleaseManifest.parse(fx.manifest()))
    assert summary == {'events': 0, 'overridden_records': 0, 'golden_fields': 0,
                       'golden_guests': 0, 'retired_guest_ids': 0, 'applied': False}


def test_summary_reports_active_release(populated):
    pool, _ = populated
    replace_release(pool, fx.prepared(), release_manifest=fx.manifest(), apply=True)
    summary = ReviewStore(pool).summary()
    assert summary['release']['source_run_id'] == fx.RUN
    assert summary['release']['resolver_version'] == fx.RESOLVER
    assert summary['release']['metadata'] == {'resolver': 'splink', 'generator_version': 'v4.1'}
    assert summary['archived_releases'] == 1
    assert summary['case_counts'] == {'REVIEW': 3}


def test_schema_migrations_rerun_cleanly(steward_db):
    from conftest import STEWARD
    with steward_db.connection() as conn:
        conn.execute((STEWARD / 'schema.sql').read_text())
        conn.execute((STEWARD / 'schema.sql').read_text())


def test_concurrent_app_writes_are_blocked_while_replacing(populated, monkeypatch):
    import psycopg
    pool, prior = populated
    original, blocked = import_store.insert_cases, []

    def insert_while_locked(conn, prepared):
        # A second session (the app) tries to start an agent run mid-replacement.
        with pool.connection() as other:
            other.execute("SET lock_timeout = '200ms'")
            try:
                other.execute("INSERT INTO larkhaven_steward.agent_runs (run_id,case_id,actor,mode,status) "
                              "VALUES ('late',%s,%s,'confirm','QUEUED')", (prior.cases[0].case_id, ACTOR))
            except psycopg.errors.LockNotAvailable:
                blocked.append(True)
        original(conn, prepared)
    monkeypatch.setattr(import_store, 'insert_cases', insert_while_locked)
    assert replace_release(pool, fx.prepared(), release_manifest=fx.manifest(), apply=True)['outcome'] == 'replaced'
    assert blocked == [True]
    assert counts(pool)['agent_runs'] == 0
