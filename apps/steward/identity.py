"""Persistent guest identities and golden-record survivorship for steward decisions.

The resolver keeps guest IDs stable across releases (resolution/splink_v4/graph.py
``reconcile``): an existing ID keeps its largest continuing fragment and, when
fragments merge, the oldest ID survives and the others become aliases. Steward
decisions follow the same rules, one state change at a time, so a steward merge
keeps an existing guest ID instead of minting a new one, and an unmerge revives
the retired ID rather than inventing a third.

Pure functions only: no I/O. ``store.py`` supplies the release identity context
(pipeline ID per record, ID creation times) and the case's decisions.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256

# App field -> (resolver field, ordering). Mirrors SURVIVORSHIP in
# resolution/splink_v4/release.py; the release's own rules override these
# defaults when import_identity_context.py has imported them.
DEFAULT_RULES = {
    'name': 'priority', 'given_name': 'priority', 'family_name': 'priority',
    'email': 'recent', 'phone': 'recent', 'date_of_birth': 'priority',
    'address': 'recent', 'work_email': 'recent', 'work_phone': 'recent',
    'work_address': 'recent', 'company_name': 'recent', 'contact_context': 'recent',
}
RESOLVER_FIELD = {
    'name': 'full_name', 'given_name': 'given_name', 'family_name': 'family_name',
    'email': 'personal_email', 'phone': 'personal_phone', 'date_of_birth': 'dob_usable',
    'address': 'home_address', 'work_email': 'work_email', 'work_phone': 'work_phone',
    'work_address': 'work_address', 'company_name': 'company_name',
}
APP_FIELD = {v: k for k, v in RESOLVER_FIELD.items()}
DEFAULT_PRIORITY = 100
STREET_FIELDS = frozenset(('address', 'work_address'))


def sortable(value) -> str:
    """Creation times compare as UTC ISO strings; unknown sorts last."""
    if value is None:
        return '~'
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return value
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def mint(source_run_id: str, case_id: str, records) -> str:
    """A new guest ID for a fragment no existing or retired ID can claim.

    Deterministic, so retries and replays produce the same ID; the material differs
    from the resolver's so the two never collide.
    """
    material = '|'.join(['steward', source_run_id, case_id, *sorted(records)])
    return 'cus_' + sha256(material.encode()).hexdigest()[:28]


def reconcile(groups, current, origin, created, retired, mint_for):
    """Assign an ID to each new group.

    ``current`` maps each record to its ID before the change and ``origin`` to its
    resolver ID.
    ``created`` maps IDs to sortable creation times; ``retired`` maps IDs that were
    aliased away earlier to the records they last held.

    Returns (ids, aliases, revived, minted): one ID per group, (retired, surviving)
    pairs, IDs brought back from retirement and newly minted IDs.
    """
    fragments = [tuple(sorted(group)) for group in groups]
    overlaps, own = defaultdict(Counter), defaultdict(Counter)
    for i, fragment in enumerate(fragments):
        for record in fragment:
            old = current[record]
            overlaps[old][i] += 1
            if origin.get(record) == old:
                own[old][i] += 1
    # An ID first follows its own resolver records (so an unmerge hands each ID back
    # to its original records), then the largest fragment, then key order. For
    # resolver IDs every record is its own, so this is the resolver's rule.
    claim = {old: min(counts, key=lambda i: (-own[old][i], -counts[i], fragments[i]))
             for old, counts in overlaps.items()}
    claimants = defaultdict(list)
    for old, i in claim.items():
        claimants[i].append(old)
    ids, aliases, revived, minted, used = [None] * len(fragments), [], [], [], set()
    for i in range(len(fragments)):
        if claimants[i]:
            surviving = min(claimants[i], key=lambda old: (sortable(created.get(old)), old))
            aliases.extend((old, surviving) for old in sorted(claimants[i]) if old != surviving)
            ids[i] = surviving
            used.add(surviving)
    for i, fragment in enumerate(fragments):
        if ids[i]:
            continue
        members = set(fragment)
        candidates = [(len(members & held), old) for old, held in retired.items()
                      if old not in used and members & held]
        if candidates:
            best = min(candidates, key=lambda c: (-c[0], sortable(created.get(c[1])), c[1]))[1]
            ids[i] = best
            revived.append(best)
        else:
            ids[i] = mint_for(fragment)
            minted.append(ids[i])
        used.add(ids[i])
    return ids, aliases, revived, minted


def timeline(*, source_run_id, case_id, origin, created, decisions):
    """Replay a case's decisions from the resolver baseline.

    ``origin`` maps every case record to its resolver ID. ``decisions`` are in
    applied order, each a dict with ``decision_id``, ``action``, ``groups`` and
    ``created_at``. Deferrals do not change identity. Returns (steps, final) where
    each step adds ``identities`` [{customer_id, records}], ``aliases``, ``revived``
    and ``minted``; ``final`` maps records to IDs after the last decision.
    """
    current = dict(origin)
    created = dict(created)
    retired: dict[str, frozenset] = {}
    steps = []
    for decision in decisions:
        if decision['action'] == 'DEFER':
            steps.append({**decision, 'identities': None, 'aliases': [], 'revived': [], 'minted': []})
            continue
        groups = [tuple(group) for group in decision['groups']]
        ids, aliases, revived, minted = reconcile(
            groups, current, origin, created, retired,
            lambda fragment: mint(source_run_id, case_id, fragment))
        held = defaultdict(set)
        for record, old in current.items():
            held[old].add(record)
        for old, _ in aliases:
            retired[old] = frozenset(held[old])
        for old in revived:
            retired.pop(old, None)
        for new in minted:
            created.setdefault(new, decision.get('created_at'))
        current = {record: ids[i] for i, group in enumerate(groups) for record in group}
        steps.append({**decision,
                      'identities': [{'customer_id': ids[i], 'records': sorted(group)}
                                     for i, group in enumerate(groups)],
                      'aliases': [list(pair) for pair in aliases],
                      'revived': revived, 'minted': minted})
    return steps, current


def baseline_groups(origin):
    groups = defaultdict(list)
    for record, customer in sorted(origin.items()):
        groups[customer].append(record)
    return dict(groups)


def rule_winner(records, field, ordering, priorities):
    """The record whose value survives for ``field`` under the release rule.

    Same ordering as the resolver: ``priority`` = most trusted source first, then
    most recent; ``recent`` = most recent first, then source priority. Ties break
    on record key. ``records`` are dicts in the public record shape.
    """
    candidates = [r for r in records if r.get(field) not in (None, '')]
    if field in STREET_FIELDS:
        # The resolver keeps an address only when it has a street line (release.py
        # survivorship_candidates); records join line1, suburb, state, postcode, country.
        candidates = [r for r in candidates if str(r[field]).count(',') >= 4]
    if not candidates:
        return None

    def priority(r):
        return priorities.get(r.get('source_system'), DEFAULT_PRIORITY)

    def recency(r):
        value = r.get('source_updated_at')
        return sortable(value) if value else ''
    if ordering == 'priority':
        ranked = sorted(candidates, key=lambda r: r['record_key'])
        ranked.sort(key=recency, reverse=True)
        ranked.sort(key=priority)
    else:
        ranked = sorted(candidates, key=lambda r: (priority(r), r['record_key']))
        ranked.sort(key=recency, reverse=True)
        # Records with no update time sort after dated ones.
        ranked.sort(key=lambda r: not r.get('source_updated_at'))
    return ranked[0]['record_key']


def golden_record(records, *, rules, priorities, choices=None, fields=None):
    """Surviving value per field with its source and how it was chosen.

    ``choices`` maps field -> record key chosen by a steward. A choice that agrees
    with the rule is reported as the rule; one that overrides it as ``steward``.
    """
    choices = choices or {}
    by_key = {r['record_key']: r for r in records}
    result = []
    for field in fields or DEFAULT_RULES:
        ordering = rules.get(field, DEFAULT_RULES.get(field, 'recent'))
        winner = rule_winner(records, field, ordering, priorities)
        chosen = choices.get(field)
        if chosen in by_key and by_key[chosen].get(field) not in (None, ''):
            basis = ordering if chosen == winner else 'steward'
            winner = chosen
        else:
            basis = ordering
        if winner is None:
            continue
        source = by_key[winner]
        result.append({'field': field, 'value': source[field], 'record_key': winner,
                       'source_system': source['source_system'],
                       'source_record_id': source.get('source_record_id'),
                       'source_updated_at': source.get('source_updated_at'), 'basis': basis})
    return result
