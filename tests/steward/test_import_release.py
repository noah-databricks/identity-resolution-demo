from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / 'apps/steward'))
from domain import InvalidDecision
from import_release import ReleaseManifest, SnapshotReader, SPECS, verify_release


def manifest():
    return {'source_run_id':'run', 'release_job_run_id':123,
        'snapshots':{key:{'table':'larkhaven_identity_demo.resolution.'+value[0],
                         'version':0,'row_count':2} for key,value in SPECS.items()}}


@pytest.mark.parametrize('table', ['truth.people', 'evaluation.results',
    'larkhaven_identity_demo.resolution.operational_source_snapshot; DROP TABLE x'])
def test_only_operational_snapshot_identifiers_accepted(table):
    value = manifest()
    value['snapshots']['sources']['table'] = table
    with pytest.raises(InvalidDecision):
        ReleaseManifest.parse(value)


def test_no_latest_or_unversioned_snapshot():
    value = manifest()
    value['snapshots']['sources']['version'] = 'latest'
    with pytest.raises(InvalidDecision):
        ReleaseManifest.parse(value)


def test_keyset_reader_pins_version_keeps_nulls_and_checks_count():
    reader = SnapshotReader(None, 'warehouse', ReleaseManifest.parse(manifest()), page_size=1)
    calls = []
    def query(sql, params):
        calls.append((sql, params))
        if len(calls) <= 2:
            return iter([{'record_key':'ab'[len(calls)-1]}])
        return iter([])
    reader.query = query
    assert list(reader.rows('sources')) == [{'record_key':'a'}, {'record_key':'b'}]
    assert all('VERSION AS OF 0' in sql for sql,_ in calls)
    assert all("'ignoreNullFields', 'false'" in sql for sql,_ in calls)
    assert calls[1][1] == {'key0':'a'}
    assert all('SELECT *' not in sql for sql,_ in calls)


def test_short_snapshot_fails_instead_of_partial_import():
    reader = SnapshotReader(None, 'w', ReleaseManifest.parse(manifest()))
    reader.query = lambda *args: iter([{'record_key':'a'}])
    with pytest.raises(InvalidDecision, match='row count'):
        list(reader.rows('sources'))


@pytest.mark.parametrize('status', ['FAILED', 'CANCELED', 'RUNNING'])
def test_apply_requires_successful_release(status):
    workspace = SimpleNamespace(jobs=SimpleNamespace(get_run=lambda **kw:
        SimpleNamespace(state=SimpleNamespace(result_state=SimpleNamespace(value=status)))))
    with pytest.raises(InvalidDecision, match='has not succeeded'):
        verify_release(workspace, ReleaseManifest.parse(manifest()))
