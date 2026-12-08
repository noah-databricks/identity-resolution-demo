import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from test_import_release import manifest
from import_release import BulkSnapshotReader, ReleaseManifest
from domain import InvalidDecision


def test_spool_replays_once_and_is_removed():
    with BulkSnapshotReader(None, 'w', ReleaseManifest.parse(manifest())) as reader:
        calls = []
        def rows(key):
            calls.append(key)
            yield {'record_key': '张'}
        reader.download_rows = rows
        assert list(reader.rows('sources')) == list(reader.rows('sources'))
        assert calls == ['sources']
        path = Path(reader.spool.name)
    assert not path.exists()


def test_partial_download_is_not_marked_complete():
    with BulkSnapshotReader(None, 'w', ReleaseManifest.parse(manifest())) as reader:
        def rows(key):
            yield {'record_key':'a'}
            raise InvalidDecision('incomplete')
        reader.download_rows = rows
        with pytest.raises(InvalidDecision):
            list(reader.rows('sources'))
        assert not reader.complete


def test_external_chunks_validate_count_and_order(monkeypatch):
    seen = []
    link = NS(row_offset=0, row_count=2, external_link='https://storage.example/chunk', http_headers={})
    response = NS(status=NS(state=NS(value='SUCCEEDED')), statement_id='s',
        manifest=NS(truncated=False, total_row_count=2, chunks=[NS(chunk_index=0)]))
    api = NS(execute_statement=lambda **kw: (seen.append(kw) or response),
        get_statement_result_chunk_n=lambda *a: NS(external_links=[link]))
    class Download:
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def json(self): return [[json.dumps({'record_key':k})] for k in ('a','b')]
    def get(url, **kw):
        assert not kw['headers']
        assert kw['allow_redirects'] is False
        return Download()
    monkeypatch.setattr('requests.get', get)
    reader = BulkSnapshotReader(NS(statement_execution=api), 'w', ReleaseManifest.parse(manifest()))
    assert len(list(reader.download_rows('sources'))) == 2
    assert 'VERSION AS OF 0' in seen[0]['statement']
    assert seen[0]['disposition'].value == 'EXTERNAL_LINKS'
    link.row_count = 3
    with pytest.raises(InvalidDecision, match='Incomplete'):
        list(reader.download_rows('sources'))
