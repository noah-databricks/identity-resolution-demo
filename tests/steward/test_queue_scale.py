"""Queue paging at release scale: ~3,000 synthetic cases in local PostgreSQL.

Runs the real ReviewStore and API against schema.sql. No Lakebase writes.
"""
import time

import pytest
from fastapi.testclient import TestClient

import splink_fixture as fx
from api import authenticated_actor, create_app
from import_store import import_prepared
from store import ReviewStore

CASES = 3000


@pytest.fixture
def big_queue(steward_db):
    prepared = fx.prepared(cases=CASES)
    assert len(prepared.cases) == CASES
    import_prepared(steward_db, prepared, release_manifest=fx.manifest(cases=CASES))
    with steward_db.connection() as conn:
        conn.execute('ANALYZE larkhaven_steward.review_cases')
    app = create_app(store=ReviewStore(steward_db))
    app.dependency_overrides[authenticated_actor] = lambda: 'steward@example.com'
    with TestClient(app) as client:
        yield client


def timed(client, url):
    start = time.perf_counter()
    response = client.get(url)
    assert response.status_code == 200, response.text
    return response.json(), time.perf_counter() - start


@pytest.mark.parametrize('sort', ['oldest', 'confidence'])
def test_every_page_is_complete_ordered_and_fast(big_queue, sort):
    seen, slowest = [], 0.0
    for offset in range(0, CASES, 30):
        page, elapsed = timed(big_queue, f'/api/cases?status=REVIEW&sort={sort}&offset={offset}&limit=30')
        assert page['total'] == CASES
        assert len(page['items']) == 30
        seen += [item['case_id'] for item in page['items']]
        slowest = max(slowest, elapsed)
    # Stable ordering: 100 pages cover every case exactly once.
    assert len(seen) == len(set(seen)) == CASES
    print(f'{sort}: slowest of 100 pages {slowest * 1000:.0f} ms')
    assert slowest < 0.5


def test_queue_rows_carry_records_but_not_pair_evidence(big_queue):
    page, _ = timed(big_queue, '/api/cases?offset=2970&limit=30&masked=false')
    item = page['items'][-1]
    assert len(item['records']) == 3 and 'pair_evidence' not in item
    assert item['source_run_id'] == fx.RUN
    # Splink REVIEW pairs carry a match probability, so the queue labels the score as one.
    assert item['confidence_kind'] == 'match_probability'


def test_search_and_summary_at_scale(big_queue):
    page, elapsed = timed(big_queue, '/api/cases?search=Oliver&limit=30')
    assert page['total'] == CASES // 3 and elapsed < 0.5
    summary, _ = timed(big_queue, '/api/summary')
    assert summary['case_counts'] == {'REVIEW': CASES}
    assert summary['release']['source_run_id'] == fx.RUN
    assert summary['release']['summary']['cases'] == CASES


def test_case_detail_at_scale(big_queue):
    page, _ = timed(big_queue, '/api/cases?offset=1500&limit=1')
    detail, elapsed = timed(big_queue, f"/api/cases/{page['items'][0]['case_id']}")
    assert len(detail['pair_evidence']) == 3 and elapsed < 0.5
