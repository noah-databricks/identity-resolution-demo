"""Demo reset reconstructs the exact imported payloads and proves it by fingerprint."""
from dataclasses import asdict, replace
from pathlib import Path
import json
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / 'apps/steward'))
from reset_demo import baselines, import_fingerprint
from test_integration import decision, mapping, prepare


def imported():
    prepared = prepare(mappings=[mapping('a', 'one', 'p', True), mapping('b', provisional='p'),
                                 mapping('c', provisional='q', review=True), mapping('d', provisional='q')],
                       pairs=[decision('a', 'b'), decision('c', 'd')])
    # JSON round trip, as stored in Lakebase JSONB.
    return prepared, {c.case_id: json.loads(json.dumps(asdict(c))) for c in prepared.cases}


class Conn:
    def __init__(self, rows, decisions=(), summary=None):
        self.rows, self.decisions, self.summary = rows, list(decisions), summary

    def execute(self, query, params=None):
        self.query = query
        return self

    def fetchall(self):
        if 'FROM larkhaven_steward.decisions' in self.query:
            return self.decisions
        if 'import_batches' in self.query:
            return [('run', self.summary)]
        return self.rows


def test_decided_case_is_restored_from_its_first_decision_and_matches_import():
    prepared, payloads = imported()
    decided_id = next(iter(payloads))
    original = payloads[decided_id]
    decided = {**original, 'version': 3, 'current_groups': [[k for g in original['current_groups'] for k in g]],
               'golden_fields': [{'name': 'a'}]}
    rows = [(case_id, decided if case_id == decided_id else p, None) for case_id, p in payloads.items()]
    conn = Conn(rows, [(decided_id, original['current_groups'], 1)], prepared.summary())
    restored = baselines(conn)
    assert restored[decided_id] == {**original, 'golden_fields': []}
    computed, recorded = import_fingerprint(conn, restored)
    assert computed == recorded == prepared.fingerprint


def test_stored_baseline_wins_over_reconstruction():
    prepared, payloads = imported()
    rows = [(case_id, {**p, 'version': 9}, p) for case_id, p in payloads.items()]
    assert baselines(Conn(rows)) == payloads


def test_changed_case_without_decision_is_refused():
    _, payloads = imported()
    case_id, payload = next(iter(payloads.items()))
    with pytest.raises(ValueError, match='baseline unknown'):
        baselines(Conn([(case_id, {**payload, 'version': 2}, None)]))


def test_wrong_baseline_is_detected_by_import_fingerprint():
    prepared, payloads = imported()
    case_id = next(iter(payloads))
    tampered = {**payloads, case_id: {**payloads[case_id], 'current_groups': [['a', 'b']]}}
    computed, recorded = import_fingerprint(Conn([], summary=prepared.summary()), tampered)
    assert computed != recorded
