"""HTTP contract tests. These do not substitute for deployed/Lakebase tests."""
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parents[2] / 'apps/steward'))
from api import create_app
from domain import IdentityRecord, ReviewCase, validate_proposal, authorize_apply


class Store:
    def __init__(self):
        self.case = ReviewCase('case', 'release', 1,
            (IdentityRecord('a', 'Bookings', 'a', name='Private Guest', email='private@example.test'),
             IdentityRecord('b', 'Bookings', 'b', name='Private Guest')),
            (('a',), ('b',)))
        self.proposals = {}
        self.applied = []

    def get_case(self, key):
        if key != self.case.case_id:
            raise KeyError(key)
        return self.case

    def summary(self):
        return {'case_counts': {'REVIEW': 1}, 'source': 'Lakebase review queue', 'release': None}

    def count_cases(self, **kwargs):
        self.last_count_query = kwargs
        return 1

    def list_cases(self, **kwargs):
        self.last_query = kwargs
        return [{'case': self.case, 'status': 'REVIEW', 'pipeline_confidence': 0.6,
                 'imported_at': None, 'updated_at': None}]

    def propose(self, proposal):
        validate_proposal(self.case, proposal)
        self.proposals[proposal.proposal_id] = proposal

    def apply(self, proposal_id, **kwargs):
        proposal = self.proposals[proposal_id]
        authorize_apply(self.case, proposal, **{k: v for k, v in kwargs.items() if k != 'request_id'})
        self.applied.append(kwargs)
        return {'decision_id': 'decision', 'case_version': 2, 'replayed': False}

    def confirm(self, proposal_id, **kwargs):
        mode = 'manual' if self.proposals[proposal_id].origin == 'human' else 'confirm'
        return self.apply(proposal_id, mode=mode, **kwargs)


@pytest.fixture
def api():
    store = Store()
    with TestClient(create_app(store)) as client:
        yield client, store


HEADERS = {'x-forwarded-email': 'reviewer@example.test', 'x-steward-request': '1'}


def payload(store):
    return {'case_version': 1, 'evidence_fingerprint': store.case.fingerprint,
            'action': 'MERGE', 'groups': [['a', 'b']], 'rationale': 'Corroborated identity'}


def test_requires_authentication(api):
    client, _ = api
    assert client.get('/api/cases/case').status_code == 401
    assert client.get('/').status_code == 401


def test_manual_golden_fields_round_trip_and_invalid_source(api):
    client, store = api
    body = payload(store) | {'golden_fields': [{'name':'b', 'email':'a'}]}
    response = client.post('/api/cases/case/proposals', json=body, headers=HEADERS)
    assert response.status_code == 201
    saved = response.json()
    p = store.proposals[saved['proposal_id']]
    assert p.golden_fields == ({'name':'b', 'email':'a'},)
    assert saved['confirmation_digest'] == p.confirmation_digest
    bad = body | {'golden_fields': [{'name':'outside'}]}
    assert client.post('/api/cases/case/proposals', json=bad, headers=HEADERS).status_code == 422


def test_frontend_and_real_identity_routes(api):
    client, _ = api
    page = client.get('/', headers=HEADERS)
    assert page.status_code == 200
    assert 'Source comparison' in page.text
    assert '/assets/app.js' in page.text
    assert '99.2%' not in page.text
    assert client.get('/assets/app.js').status_code == 200
    assert client.get('/api/whoami', headers=HEADERS).json() == {
        'email':'reviewer@example.test', 'execution_identity':'app_service_principal'}
    assert client.get('/api/summary', headers=HEADERS).json()['case_counts']['REVIEW'] == 1


def test_case_is_masked_before_serialization(api):
    client, _ = api
    result = client.get('/api/cases/case', headers=HEADERS)
    assert result.status_code == 200
    assert 'Private Guest' not in result.text
    assert 'private@example.test' not in result.text
    assert result.headers['cache-control'] == 'no-store'
    assert client.get('/api/cases/case?masked=false', headers=HEADERS).json()['records'][0]['name'] == 'Private Guest'


def test_queue_count_uses_same_filter_as_page(api):
    client, store = api
    response = client.get('/api/cases?status=DEFERRED&search=Guest&offset=30', headers=HEADERS)
    assert response.status_code == 200
    assert response.json()['total'] == 1
    assert store.last_count_query == {'status': 'DEFERRED', 'search': 'Guest'}
    assert store.last_query['search'] == store.last_count_query['search']
    assert store.last_query['status'] == store.last_count_query['status']


def test_cross_site_and_non_application_writes_denied(api):
    client, store = api
    assert client.post('/api/cases/case/proposals', json=payload(store),
                       headers={'x-forwarded-email': HEADERS['x-forwarded-email']}).status_code == 403
    assert client.post('/api/cases/case/proposals', json=payload(store),
                       headers={**HEADERS, 'sec-fetch-site': 'cross-site'}).status_code == 403


def test_actor_and_auto_cannot_be_injected(api):
    client, store = api
    for field, value in [('created_by', 'admin'), ('origin', 'agent'), ('mode', 'auto')]:
        assert client.post('/api/cases/case/proposals', json={**payload(store), field: value},
                           headers=HEADERS).status_code == 422


def test_proposal_does_not_apply_until_exact_confirmation(api):
    client, store = api
    response = client.post('/api/cases/case/proposals', json=payload(store), headers=HEADERS)
    assert response.status_code == 201
    proposal = response.json()
    assert not store.applied
    assert store.proposals[proposal['proposal_id']].created_by == HEADERS['x-forwarded-email']
    url = '/api/proposals/' + proposal['proposal_id'] + '/confirm'
    assert client.post(url, json={'request_id': 'r1', 'confirmed_digest': '0'*64}, headers=HEADERS).status_code == 422
    assert not store.applied
    assert client.post(url, json={'request_id': 'r1', 'confirmed_digest': proposal['confirmation_digest']}, headers=HEADERS).status_code == 200
    assert len(store.applied) == 1
    assert store.applied[0]['mode'] == 'manual'


def test_stale_proposal_conflicts(api):
    client, store = api
    assert client.post('/api/cases/case/proposals', json={**payload(store), 'case_version': 2},
                       headers=HEADERS).status_code == 409


def test_unknown_case_is_generic_404(api):
    client, _ = api
    result = client.get('/api/cases/missing', headers=HEADERS)
    assert result.status_code == 404
    assert result.json() == {'detail': 'Not found'}


def test_queue_is_bounded_sorted_and_masked(api):
    client, store = api
    result = client.get('/api/cases?sort=confidence&limit=10&offset=20', headers=HEADERS)
    assert result.status_code == 200
    assert 'Private Guest' not in result.text
    assert store.last_query == {'status': 'REVIEW', 'sort': 'confidence', 'limit': 10, 'offset': 20, 'search': ''}
    for query in ('limit=101', 'offset=-1', 'sort=arbitrary', 'status=arbitrary'):
        assert client.get('/api/cases?' + query, headers=HEADERS).status_code == 422


def test_search_is_bounded_and_forwarded_as_data(api):
    client, store = api
    assert client.get('/api/cases', params={'search': "张_' OR 1=1"}, headers=HEADERS).status_code == 200
    assert store.last_query['search'] == "张_' OR 1=1"
    assert client.get('/api/cases', params={'search': 'a'*101}, headers=HEADERS).status_code == 422


def test_agent_routes_reject_actor_and_evidence_injection(api):
    client, _ = api
    body = {'case_version': 1, 'request_id': 'r', 'mode': 'confirm', 'message': 'Review'}
    assert client.post('/api/cases/case/agent-runs', json=body, headers=HEADERS).status_code == 503
    for field in ('actor', 'case_snapshot', 'truth_id'):
        assert client.post('/api/cases/case/agent-runs', json={**body, field: 'injected'},
                           headers=HEADERS).status_code == 422


def test_agent_routes_forward_authenticated_actor():
    class Agents:
        def list_runs(self, case_id, **kwargs):
            self.last = kwargs
            return []
        def enqueue(self, **kwargs):
            self.last = kwargs
            return {'run_id': 'r', 'replayed': False}
        def read_run(self, run_id, **kwargs):
            self.last = kwargs
            return {'run_id': run_id, 'events': []}
    agents = Agents()
    with TestClient(create_app(Store(), agents)) as client:
        result = client.post('/api/cases/case/agent-runs', headers=HEADERS,
            json={'case_version': 1, 'request_id': 'request', 'mode': 'auto', 'message': 'Review'})
        assert result.status_code == 202
        assert agents.last['actor'] == HEADERS['x-forwarded-email']
        assert agents.last['mode'] == 'auto'
        assert client.get('/api/agent-runs/r?after=4', headers=HEADERS).status_code == 200
        assert agents.last == {'actor': HEADERS['x-forwarded-email'], 'after': 4, 'masked': True}
        assert client.get('/api/cases/case/agent-runs', headers=HEADERS).json() == {'items': []}
        assert agents.last == {'actor': HEADERS['x-forwarded-email'], 'masked': True}
