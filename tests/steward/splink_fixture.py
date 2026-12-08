"""Contract fixture for a Splink-style resolver release (no live data).

Mirrors what import_release.BulkSnapshotReader yields for a probabilistic
release in larkhaven_identity_demo.resolution_splink_v4: the DOB provenance flags
are present, hybrid-only similarity and exact-match flags are projected as NULL,
and each pair carries a match probability, a total match weight, per-comparison
match weights and the safety rule (Splink ``decision_reason``) that routed it.
All names and contacts are invented.
"""
from source_adapter import DOB_FLAGS, FLAGS, SIMILARITIES

RUN = 'splink-v4-fixture'
RESOLVER = 'splink-v4.0-provisional-v1'
SCHEMA = 'larkhaven_identity_demo.resolution_splink_v4'

GUESTS = (
    ('Amelia', 'Nguyen', 'amelia.nguyen@example.com', '+61 400 111 222', '1988-04-12',
     '12 Bay St', 'Double Bay'),
    ('Oliver', 'Papadopoulos', 'oliver.p@example.net', '+61 400 333 444', '1979-11-02',
     '3 King St', 'Newtown'),
    ('Mei', 'Chen', 'mei.chen@example.org', '+61 400 555 666', '1992-07-30',
     '88 George St', 'Sydney'),
)

# (comparison, level label, match weight) per pair shape. With the prior below,
# each pair's probability is consistent with the Splink v3/v4 policy rule it carries.
WEIGHTS = {
    'conflicting_contacts': [('name_n', 'Exact', 7.84), ('personal_email_n', 'Disagree', -4.12),
                             ('personal_phone_n', 'Disagree', -3.37), ('dob_usable', 'Missing', 0.0),
                             ('home_address_n', 'Exact', 5.91)],
    'personal_contact': [('name_n', 'Normalised edit similarity >= 0.9', 4.46),
                         ('personal_email_n', 'Exact', 9.72), ('personal_phone_n', 'Missing', 0.0),
                         ('dob_usable', 'Exact', 6.05), ('home_address_n', 'Disagree', -1.88)],
    'insufficient': [('name_n', 'Normalised edit similarity >= 0.9', 6.52),
                     ('personal_email_n', 'Missing', 0.0), ('personal_phone_n', 'Exact', 9.81),
                     ('dob_usable', 'Missing', 0.0), ('home_address_n', 'Disagree', -2.64)],
}
PRIOR_WEIGHT = -13.29
SHAPES = {
    ('a', 'b'): ('REVIEW', 'CONFLICTING_PERSONAL_CONTACTS_REVIEW', 'conflicting_contacts', ['INSUFFICIENT_EVIDENCE_REVIEW']),
    ('a', 'c'): ('AUTO_MATCH', 'PERSONAL_CONTACT_AND_DOB', 'personal_contact', []),
    ('b', 'c'): ('REVIEW', 'INSUFFICIENT_EVIDENCE_REVIEW', 'insufficient', ['INSUFFICIENT_EVIDENCE_REVIEW']),
}


def probability(weight):
    odds = 2 ** weight
    return round(odds / (1 + odds), 6)


def source_row(key, system, given, family, email, phone, dob, line1, suburb):
    return {'record_key': key, 'source_system': system, 'source_record_id': key.upper(),
            'given_name': given, 'family_name': family, 'full_name': f'{given} {family}',
            'personal_email': email, 'work_email': None, 'personal_phone': phone, 'work_phone': None,
            'date_of_birth': dob, 'home_address_line1': line1, 'home_suburb': suburb,
            'home_state': 'NSW', 'home_postcode': '2000', 'home_country': 'AU',
            'work_address_line1': None, 'work_suburb': None, 'work_state': None,
            'work_postcode': None, 'work_country': None, 'company_name': None,
            'source_updated_at': '2026-09-01T10:00:00'}


def decision_row(left, right, decision, rule, shape, safeguards, *, run=RUN, native=False):
    comparisons = WEIGHTS[shape]
    weight = round(PRIOR_WEIGHT + sum(w for _, _, w in comparisons), 6)
    row = dict.fromkeys(FLAGS + SIMILARITIES, None) | dict.fromkeys(DOB_FLAGS, 0) | {
        'resolution_run_id': run, 'resolver_version': RESOLVER,
        'left_record_key': left, 'right_record_key': right, 'decision': decision,
        'evidence_score': probability(weight), 'candidate_routes': ['BLOCKING_RULE'],
        'evidence_reasons': [rule], 'safeguards_triggered': safeguards,
        'decision_explanation': f'Splink match probability {probability(weight):.3f}; routed by {rule}.',
        'match_probability': probability(weight), 'match_weight': weight, 'decision_reason': rule}
    if shape == 'personal_contact':
        row['valid_dob_exact'] = 1
    if native:
        for name, level, w in comparisons:
            row['bf_' + name] = 2 ** w
            row['gamma_' + name] = -1 if level == 'Missing' else 0 if level == 'Disagree' else 2
    else:
        row['comparison_match_weights'] = [{'comparison': n, 'level': l, 'match_weight': w}
                                           for n, l, w in comparisons]
    return row


def release(cases=3, *, run=RUN, native=False):
    """(sources, mappings, decisions) for ``cases`` quarantined 3-record components."""
    sources, mappings, decisions = [], [], []
    systems = ('Bookings', 'Opera PMS', 'Mailchimp')
    for i in range(cases):
        given, family, email, phone, dob, line1, suburb = GUESTS[i % len(GUESTS)]
        given = given if i < len(GUESTS) else f'{given}{i}'
        keys = {k: f'{k}{i:05d}' for k in 'abc'}
        variants = {'a': (email, phone, dob), 'b': (f'{given.lower()}@example.com', '+61 499 000 000', None),
                    'c': (email, None, dob)}
        for k, system in zip('abc', systems):
            e, p, d = variants[k]
            sources.append(source_row(keys[k], system, given, family, e, p, d, line1, suburb))
            mappings.append({'resolution_run_id': run, 'resolver_version': RESOLVER, 'record_key': keys[k],
                             'customer_id': f'cust-{i}-{"a" if k != "b" else "b"}',
                             'provisional_customer_id': f'prov-{i}', 'cluster_requires_review': k == 'a'})
        for (l, r), (decision, rule, shape, safeguards) in SHAPES.items():
            decisions.append(decision_row(keys[l], keys[r], decision, rule, shape, safeguards,
                                          run=run, native=native))
    return sources, mappings, decisions


def manifest(cases=3, *, run=RUN, job=987654321):
    return {'source_run_id': run, 'release_job_run_id': job,
            'metadata': {'resolver': 'splink', 'generator_version': 'v4.1'},
            'snapshots': {
                'sources': {'table': SCHEMA + '.operational_source_snapshot', 'version': 3,
                            'row_count': 3 * cases},
                'mappings': {'table': SCHEMA + '.operational_mapping_snapshot', 'version': 3,
                             'row_count': 3 * cases},
                'decisions': {'table': SCHEMA + '.operational_review_evidence_snapshot', 'version': 3,
                              'row_count': 3 * cases}}}


def prepared(cases=3, *, run=RUN, native=False):
    from integration import prepare_import
    sources, mappings, decisions = release(cases, run=run, native=native)
    return prepare_import(source_run_id=run, sources=sources, mappings=mappings,
                          decisions=lambda: iter(decisions))
