"""Publisher acknowledgement ordering, without remote writes."""
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from test_publication import event
from publish_reviews import publish


class Pool:
    def __init__(self, snapshots, golden=()):
        self.snapshots = snapshots
        self.acknowledged = []
        self.golden = list(golden)
        self.last = ''
        self.active = True

    def connection(self):
        return nullcontext(self)

    def transaction(self):
        return nullcontext()

    def execute(self, query, params=None):
        self.last = query
        if query.startswith('UPDATE'):
            self.acknowledged.append(params[0])
        return self

    def fetchone(self):
        if 'release_guest_records' in self.last:
            return (0,)  # no identity context imported
        return ({'snapshots': self.snapshots}, self.active)

    def fetchall(self):
        if 'reviewed_golden_fields' in self.last:
            return self.golden
        return [(event(),)]


class Sql:
    def __init__(self, fail=False):
        self.statements = []
        self.parameters = []
        self.fail = fail
        self.profile_rows = 0
        self.deferred = ['0', '0', '0']

    def run(self, query, **parameters):
        self.statements.append(query)
        self.parameters.append(parameters)
        if query.startswith('SELECT count(*) FROM larkhaven_identity_demo.gold.reviewed_customer_profiles'):
            return [[str(self.profile_rows)]]
        if query.startswith('SELECT count'):
            return [['3', '3', '3'] + self.deferred]
        if query.lstrip().startswith('INSERT INTO'):
            self.profile_rows += len(__import__('json').loads(parameters['payload']))
        if query.startswith('CREATE OR REPLACE') and self.fail:
            raise RuntimeError('Gold write failed')
        return []


@pytest.fixture
def manifest():
    return SimpleNamespace(source_run_id='release1', snapshots={
        'sources': {'table': 'demo.resolution.sources', 'version': 0, 'row_count': 3},
        'mappings': {'table': 'demo.resolution.mappings', 'version': 0, 'row_count': 3}})


def test_dry_run_never_writes_or_acknowledges(manifest):
    pool, sql = Pool(manifest.snapshots), Sql()
    assert publish(pool, sql, manifest) == {'events': 1, 'overridden_records': 3,
        'golden_fields': 0, 'golden_guests': 0, 'retired_guest_ids': 0, 'applied': False}
    assert not sql.statements and not pool.acknowledged


def test_failed_gold_write_does_not_acknowledge(manifest):
    pool, sql = Pool(manifest.snapshots), Sql(fail=True)
    with pytest.raises(RuntimeError, match='Gold write failed'):
        publish(pool, sql, manifest, apply=True)
    assert not pool.acknowledged


def test_success_acknowledges_only_after_publication(manifest):
    pool, sql = Pool(manifest.snapshots), Sql()
    assert publish(pool, sql, manifest, apply=True)['applied']
    # Should have executed Gold table creation and survivorship export
    gold_creates = [s for s in sql.statements if 'CREATE OR REPLACE TABLE' in s]
    assert len(gold_creates) >= 1, "Should create at least one Gold table (reviewed_customer_identity_links)"
    assert pool.acknowledged == ['e1']


def test_manifest_mismatch_stops_before_remote_queries(manifest):
    pool, sql = Pool({}), Sql()
    with pytest.raises(ValueError, match='manifest'):
        publish(pool, sql, manifest, apply=True)
    assert not sql.statements and not pool.acknowledged


def test_cardinality_failure_does_not_replace_gold_or_acknowledge(manifest):
    class MissingRecordSql(Sql):
        def run(self, query, **parameters):
            result = super().run(query, **parameters)
            return [['2', '2', '2']] if query.startswith('SELECT count') else result

    pool, sql = Pool(manifest.snapshots), MissingRecordSql()
    with pytest.raises(ValueError, match='cardinality'):
        publish(pool, sql, manifest, apply=True)
    assert not any(q.startswith('CREATE OR REPLACE') for q in sql.statements)
    assert not pool.acknowledged


def test_changed_committed_event_stops_publication(manifest):
    class ChangedEventSql(Sql):
        def run(self, query, **parameters):
            result = super().run(query, **parameters)
            return [['different-digest']] if query.startswith('SELECT content_digest') else result

    pool, sql = Pool(manifest.snapshots), ChangedEventSql()
    with pytest.raises(ValueError, match='content differs'):
        publish(pool, sql, manifest, apply=True)
    assert not any(q.startswith('MERGE') for q in sql.statements)
    assert not pool.acknowledged


def payload(**fields):
    return {'records': [{'record_key': k, 'source_system': 'Bookings', 'source_record_id': 'src-' + k,
                         'name': 'Name ' + k, **fields.get(k, {})} for k in 'abc']}


def guest(keys):
    from publication import digest
    return 'steward-' + digest(['release1', sorted(keys)])


def golden(identity, field, value, key, decision='e1'):
    return (identity, 'c1', field, value, key, decision, 2, 'reviewer', 'confirm', payload())


def test_survivorship_publishes_chosen_values_with_provenance(manifest):
    rows = [golden(guest('ab'), 'name', 'Name b', 'b'), golden(guest('c'), 'name', 'Name c', 'c')]
    pool, sql = Pool(manifest.snapshots, rows), Sql()
    summary = publish(pool, sql, manifest, apply=True)
    assert summary['golden_fields'] == 2 and summary['golden_guests'] == 2
    insert = next(p for q, p in zip(sql.statements, sql.parameters) if 'INSERT INTO' in q)
    published = __import__('json').loads(insert['payload'])
    assert published[0] | {} == {'source_run_id': 'release1', 'guest_identity': guest('ab'),
        'case_id': 'c1', 'field_name': 'name', 'field_value': 'Name b', 'chosen_record_key': 'b',
        'source_system': 'Bookings', 'source_record_id': 'src-b', 'decision_id': 'e1',
        'applied_case_version': 2, 'reviewed_by': 'reviewer', 'review_mode': 'confirm'}
    replaced = [q for q in sql.statements if 'CREATE OR REPLACE TABLE' in q]
    assert any('reviewed_customer_profiles' in q and 'iceberg' in q for q in replaced)
    assert pool.acknowledged == ['e1']


def test_superseded_decision_choices_are_not_published(manifest):
    pool, sql = Pool(manifest.snapshots, [golden(guest('ab'), 'name', 'Name b', 'b', 'old')]), Sql()
    assert publish(pool, sql, manifest, apply=True)['golden_fields'] == 0
    assert not any('INSERT INTO' in q for q in sql.statements)


def test_choice_attributed_to_wrong_guest_stops_publication(manifest):
    pool, sql = Pool(manifest.snapshots, [golden(guest('c'), 'name', 'Name b', 'b')]), Sql()
    with pytest.raises(ValueError, match='provenance'):
        publish(pool, sql, manifest, apply=True)
    assert not sql.statements and not pool.acknowledged


def test_choice_value_must_match_source_record(manifest):
    pool, sql = Pool(manifest.snapshots, [golden(guest('ab'), 'name', 'Edited', 'b')]), Sql()
    with pytest.raises(ValueError, match='source record'):
        publish(pool, sql, manifest)


def deferred_manifest(manifest, records=2, cases=1):
    return SimpleNamespace(**vars(manifest), metadata={
        'deferred_oversized_records': records, 'deferred_oversized_cases': cases})


def test_projection_labels_deferred_oversized_records_requires_review(manifest):
    from publish_reviews import projection
    plain = projection(manifest)
    assert 'WHERE false' in plain and 'operational_deferred_review_cases' not in plain
    query = projection(deferred_manifest(manifest))
    assert "demo.resolution.operational_deferred_review_cases WHERE release_id='release1'" in query
    assert "WHEN m.cluster_requires_review OR d.case_key IS NOT NULL THEN 'REQUIRES_REVIEW'" in query
    assert "'DEFERRED_OVERSIZED'" in query and 'deferred_case_key' in query
    # A steward decision still wins, and deferred rows keep the deferred scope.
    assert query.index("'STEWARD_RESOLVED'") < query.index("'REQUIRES_REVIEW'")


def test_deferred_counts_must_match_manifest_metadata(manifest):
    pool, sql = Pool(manifest.snapshots), Sql()
    sql.deferred = ['2', '1', '0']
    assert publish(pool, sql, deferred_manifest(manifest), apply=True)['applied']
    for seen in (['1', '1', '0'], ['2', '2', '0'], ['2', '1', '1']):
        pool, sql = Pool(manifest.snapshots), Sql()
        sql.deferred = seen
        with pytest.raises(ValueError, match='deferred review records'):
            publish(pool, sql, deferred_manifest(manifest), apply=True)
        assert not any(q.startswith('CREATE OR REPLACE') for q in sql.statements)
        assert not pool.acknowledged


def test_invalid_deferred_metadata_or_release_id_is_refused(manifest):
    from publish_reviews import projection
    with pytest.raises(ValueError, match='metadata'):
        projection(deferred_manifest(manifest, records=5, cases=0))
    bad = SimpleNamespace(**{**vars(manifest), 'source_run_id': "x' OR '1'='1"})
    with pytest.raises(ValueError, match='plain identifier'):
        projection(bad)
