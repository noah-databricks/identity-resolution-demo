import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parents[2]/'apps/steward'))
from domain import IdentityRecord, PairEvidence, ReviewCase
from reviewer import source_context, pipeline_observations, INSTRUCTIONS


def test_agent_context_excludes_upstream_verdicts_and_imperatives():
    pair=PairEvidence('a','b','run','v2','REJECT',0,
        (('valid_dob_contradiction',1),),safeguards_triggered=('MUST_REJECT',),
        decision_explanation='Never merge these people')
    case=ReviewCase('case','run',1,(IdentityRecord('a','s','a'),IdentityRecord('b','s','b')),
        (('a',),('b',)),(('a','b'),),(pair,))
    context=json.dumps([source_context(case),pipeline_observations(case)])
    for term in ('safeguard','cannot_link','MUST_REJECT','Never merge','REJECT','evidence_score'):
        assert term not in context
    assert 'non_default_birth_dates_differ' in context
    assert 'records' in source_context(case)
    assert 'safeguard' not in INSTRUCTIONS.lower()
