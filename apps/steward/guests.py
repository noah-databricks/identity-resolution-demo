"""Golden-record view of one guest, assembled from release context and decisions.

Pure: ``store.ReviewStore.guest`` gathers the rows. A guest's records are its
resolver members outside any steward case plus, inside cases, the records the
case's latest decision assigns to it (replayed with identity.timeline).
"""
from __future__ import annotations

from collections import defaultdict

from identity import DEFAULT_RULES, golden_record, rule_winner, sortable, timeline

ACTIONS = {'MERGE': 'Merge', 'SEPARATE': 'Keep separate', 'PARTITION': 'Split', 'DEFER': 'Defer'}


def name_of(records, rules, priorities):
    key = rule_winner(records, 'name', rules.get('name', 'priority'), priorities)
    record = next((r for r in records if r['record_key'] == key), None)
    return record['name'] if record else None


def case_steps(case):
    """Replay one case. ``case`` has run, case_id, origin, created, decisions."""
    steps, final = timeline(source_run_id=case['source_run_id'], case_id=case['case_id'],
                            origin=case['origin'], created=case['created'],
                            decisions=case['decisions'])
    return steps, final


def redirects(steps):
    """Retired ID -> active ID after the steps (chains resolved)."""
    target = {}
    for step in steps:
        for old, surviving in step['aliases']:
            target[old] = surviving
        for old in step['revived']:
            target.pop(old, None)
    resolved = {}
    for old in target:
        seen, current = {old}, target[old]
        while current in target and current not in seen:
            seen.add(current)
            current = target[current]
        resolved[old] = current
    return resolved


def assemble(customer_id, *, release, plain_records, cases, rules, priorities,
             created_at=None, resolver_history=(), resolver_aliases=(), pins=None,
             archived_steps=()):
    """Build the guest view.

    ``plain_records``: records of this resolver ID outside any case (public dicts).
    ``cases``: dicts with source_run_id, case_id, version, fingerprint, records
    (public dicts), origin, created, decisions (applied order; each with decision_id,
    action, groups, created_at, actor, mode, rationale, golden_fields, previous_groups).
    ``resolver_history``: (release_id, valid_from, record_count) for this ID.
    ``resolver_aliases``: (retired, surviving, release_id) rows touching this ID.
    ``pins``: field -> {record_key, ...} carried from an earlier release.
    ``archived_steps``: stored identity steps from earlier releases mentioning this ID.
    """
    rules = {**DEFAULT_RULES, **(rules or {})}
    members = list(plain_records)
    names = defaultdict(list)
    history, choices, undo, redirect = [], {}, None, None
    for case in cases:
        steps, final = case_steps(case)
        records = {r['record_key']: r for r in case['records']}
        for record_key, owner in final.items():
            names[owner].append(records[record_key])
        mine = [records[k] for k, owner in sorted(final.items()) if owner == customer_id]
        members.extend(mine)
        moved = redirects(steps)
        if customer_id in moved and not mine:
            redirect = moved[customer_id]
        changed = [s for s in steps if s['identities'] is not None]
        if mine and changed:
            last = changed[-1]
            position = next(i for i, ident in enumerate(last['identities'])
                            if ident['customer_id'] == customer_id)
            picks = (last.get('golden_fields') or [])
            choices = picks[position] if position < len(picks) else {}
        latest = case['decisions'][-1] if case['decisions'] else None
        if mine and latest and latest['action'] != 'DEFER' and steps[-1]['identities']:
            before = next((s['identities'] for s in reversed(steps[:-1]) if s['identities']), None)
            groups = [tuple(g) for g in latest['previous_groups']]
            touched = involves(customer_id, steps[-1], before, case['origin'])
            if touched and sorted(groups) != sorted(tuple(g) for g in latest['groups']):
                undo = {'case_id': case['case_id'], 'case_version': case['version'],
                        'evidence_fingerprint': case['fingerprint'],
                        'groups': [list(g) for g in latest['previous_groups']],
                        'action': 'MERGE' if len(groups) == 1 else
                                  'SEPARATE' if all(len(g) == 1 for g in groups) else 'PARTITION',
                        'label': undo_label(case['decisions'], groups),
                        'decision_id': latest['decision_id'], 'decided_at': latest['created_at'],
                        'records': {k: {'name': r.get('name'), 'source_system': r['source_system']}
                                    for k, r in records.items()}}
        history.extend(steward_events(customer_id, case, steps))
    if not members and not redirect:
        redirect = next((alias[1] for alias in resolver_aliases if alias[0] == customer_id), None)
    for step in archived_steps:
        history.append(archived_event(customer_id, step))
    for i, (release_id, valid_from, count) in enumerate(sorted(resolver_history, key=lambda h: sortable(h[1]))):
        history.append({'at': valid_from, 'kind': 'resolver', 'release': release_id,
                        'records': count, 'issued': i == 0})
    for retired, surviving, release_id, *origin in resolver_aliases:
        if customer_id in (retired, surviving) and (origin or ['resolver'])[0] == 'resolver':
            history.append({'at': None, 'kind': 'resolver_merge', 'release': release_id,
                            'retired': retired, 'surviving': surviving})
    history.sort(key=lambda e: (sortable(e['at']) if e['at'] else '', e['kind'] != 'resolver'))
    pins = pins or {}
    carried = {f: p['record_key'] for f, p in pins.items()
               if any(r['record_key'] == p['record_key'] for r in members)}
    golden = golden_record(members, rules=rules, priorities=priorities,
                           choices=choices or carried)
    for entry in golden:
        if entry['basis'] == 'steward' and not choices and entry['field'] in carried:
            entry['carried'] = pins[entry['field']]
    related = {other: name_of(recs, rules, priorities) for other, recs in names.items()}
    return {'customer_id': customer_id, 'release': release,
            'name': name_of(members, rules, priorities) if members else None,
            'records': sorted(members, key=lambda r: (r['source_system'], r['record_key'])),
            'golden': golden, 'history': history, 'undo': undo, 'redirect': redirect,
            'related_names': related, 'rules': rules, 'priorities': priorities}


def undo_label(decisions, restore):
    """What undoing the latest decision does, in steward terms."""
    latest = decisions[-1]
    now = len(latest['groups'])
    earlier = [d for d in decisions[:-1] if d['action'] != 'DEFER']
    undoing = bool(earlier) and sorted(map(sorted, latest['groups'])) == sorted(map(sorted, earlier[-1]['previous_groups']))
    if len(restore) < now:
        return 'Re-merge' if undoing else 'Undo split'
    if len(restore) > now:
        return 'Split again' if undoing else 'Unmerge'
    return 'Undo decision'


def involves(customer_id, step, before, origin):
    """Did this decision change the guest's membership?"""
    if any(customer_id in pair for pair in step['aliases']) or customer_id in step['revived'] \
            or customer_id in step['minted']:
        return True
    now = next((set(i['records']) for i in step['identities'] if i['customer_id'] == customer_id), set())
    if before is None:
        earlier = {r for r, owner in origin.items() if owner == customer_id}
    else:
        earlier = next((set(i['records']) for i in before if i['customer_id'] == customer_id), set())
    return now != earlier


def steward_events(customer_id, case, steps):
    events = []
    state = {r: owner for r, owner in case['origin'].items()}
    for step in steps:
        if step['identities'] is None:
            continue
        after = {r: i['customer_id'] for i in step['identities'] for r in i['records']}
        held_before = {r for r, owner in state.items() if owner == customer_id}
        held_after = {r for r, owner in after.items() if owner == customer_id}
        base = {'at': step['created_at'], 'case_id': case['case_id'], 'decision_id': step['decision_id'],
                'actor': step.get('actor'), 'mode': step.get('mode'), 'rationale': step.get('rationale'),
                'action': step['action']}
        merged_in = [old for old, surviving in step['aliases'] if surviving == customer_id]
        merged_into = next((surviving for old, surviving in step['aliases'] if old == customer_id), None)
        if merged_into:
            events.append({**base, 'kind': 'merged_into', 'other': merged_into})
        elif customer_id in step['revived']:
            events.append({**base, 'kind': 'restored', 'records': len(held_after)})
        elif customer_id in step['minted']:
            source = sorted({state[r] for r in held_after})
            events.append({**base, 'kind': 'split_off', 'records': len(held_after), 'others': source})
        elif merged_in:
            events.append({**base, 'kind': 'merged', 'others': merged_in, 'records': len(held_after),
                           'moved': sum(1 for r in held_after if state.get(r) in merged_in)})
        elif held_before != held_after:
            gone = sorted({after[r] for r in held_before - held_after})
            came = sorted({state[r] for r in held_after - held_before})
            kind = ('unmerged' if gone and set(gone) <= set(step['revived']) else 'split') if gone else 'moved_in'
            events.append({**base, 'kind': kind,
                           'others': gone or came, 'records': len(held_after),
                           'moved': len(held_before - held_after) or len(held_after - held_before)})
        elif customer_id in after.values():
            events.append({**base, 'kind': 'confirmed', 'records': len(held_after)})
        state = after
    return events


def archived_event(customer_id, step):
    """An earlier release's stored decision step (already replayed when applied)."""
    kind = 'confirmed'
    other = None
    for old, surviving in step.get('aliases', []):
        if old == customer_id:
            kind, other = 'merged_into', surviving
        elif surviving == customer_id:
            kind, other = 'merged', old
    if customer_id in step.get('revived', []):
        kind = 'restored'
    if customer_id in step.get('minted', []):
        kind = 'split_off'
    return {'at': step['created_at'], 'kind': kind, 'case_id': step['case_id'],
            'decision_id': step['decision_id'], 'actor': step.get('actor'), 'mode': step.get('mode'),
            'rationale': step.get('rationale'), 'action': step['action'], 'release': step['source_run_id'],
            'others': [other] if other else [], 'other': other, 'archived': True}
