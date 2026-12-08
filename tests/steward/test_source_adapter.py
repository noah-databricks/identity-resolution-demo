from dataclasses import asdict, replace
from datetime import date
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / 'apps/steward'))
from source_adapter import source_record
from domain import InvalidDecision, ReviewCase, public_record
from store import load_case


def source():
    return dict(record_key='r1', source_system='Bookings', source_record_id='1',
                full_name='张雨桐', given_name='雨桐', family_name='张',
                personal_email='guest@example.test', work_email='events@example.test',
                personal_phone=None, work_phone='office-number',
                date_of_birth=date(1992, 5, 1), home_address_line1='上海市',
                home_country='CN', work_address_line1='Office', company_name='Company')


def test_unicode_sparse_fields_and_contact_separation():
    record = source_record(source())
    assert record.name == '张雨桐'
    assert record.address == '上海市, CN'
    assert record.phone is None  # Never substitute shared work contact.
    assert record.work_phone == 'office-number'
    assert record.email != record.work_email
    assert record.date_of_birth == '1992-05-01'


def test_new_context_roundtrips_through_lakebase_payload():
    case = ReviewCase('c', 'released-run', 1, (source_record(source()),), (('r1',),))
    assert load_case(asdict(case)) == case
    assert load_case(asdict(case)).fingerprint == case.fingerprint


def test_masking_covers_work_fields_and_freeform_context():
    record = replace(source_record(source()), contact_context='Ask Emily at her office')
    public = public_record(record, masked=True)
    for field in ('name', 'given_name', 'family_name', 'email', 'work_email',
                  'work_phone', 'work_address', 'company_name', 'contact_context'):
        assert public[field] == '[masked]'
    assert public['record_key'] == 'r1'
    assert public_record(record, masked=False)['contact_context'] == record.contact_context


@pytest.mark.parametrize('key', ['truth_id', 'scenario_id', 'expected_decision'])
def test_hidden_metadata_rejected(key):
    with pytest.raises(InvalidDecision, match='Non-operational'):
        source_record(source() | {key: 'secret'})


def test_unrecognized_fields_not_copied():
    assert source_record(source() | {'arbitrary_metadata': 'not allowed through'}) == source_record(source())


def test_missing_ids_rejected():
    with pytest.raises(InvalidDecision, match='identifiers'):
        source_record(source() | {'record_key': None})
