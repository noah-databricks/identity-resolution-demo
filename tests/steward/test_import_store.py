from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / 'apps/steward'))
from domain import IdentityRecord, ReviewCase, InvalidDecision, digest
from integration import PreparedImport
from import_store import import_prepared


def prepared():
    case = ReviewCase('c','run',1,(IdentityRecord('a','s','a'),IdentityRecord('b','s','b')),
                      (('a',),('b',)))
    return PreparedImport('run',(case,),(),2,2,1,1)


def database(prior=None, existing=None):
    conn = MagicMock()
    conn.execute.side_effect = [MagicMock(), MagicMock(fetchone=lambda:prior),
                               MagicMock(fetchone=lambda:existing), MagicMock()]
    pool = MagicMock()
    pool.connection.return_value = nullcontext(conn)
    conn.transaction.return_value = MagicMock()
    return pool,conn


def test_initial_import_uses_one_transaction_and_inserts_ledger_last():
    pool, conn = database()
    result = import_prepared(pool, prepared(), release_manifest={'source_run_id':'run'})
    assert result['replayed'] is False
    conn.transaction.assert_called_once()
    conn.cursor.return_value.__enter__.return_value.executemany.assert_called_once()
    assert 'import_batches' in conn.execute.call_args_list[-1].args[0]


def test_retry_never_reinserts_or_resets_review_cases():
    data = prepared()
    manifest = {'source_run_id':'run'}
    fingerprint = digest({'prepared':data.fingerprint,'manifest':manifest})
    pool, conn = database(prior=(fingerprint,data.summary(),True))
    assert import_prepared(pool, data, release_manifest=manifest)['replayed'] is True
    conn.cursor.assert_not_called()
    assert conn.execute.call_count == 2


def test_changed_release_content_refused():
    pool, conn = database(prior=('different-digest',{},True))
    with pytest.raises(InvalidDecision, match='different content'):
        import_prepared(pool,prepared(),release_manifest={'source_run_id':'run'})
    conn.cursor.assert_not_called()


def test_existing_cases_require_reconciliation():
    pool, conn = database(existing=(1,))
    with pytest.raises(InvalidDecision, match='reconciliation'):
        import_prepared(pool,prepared(),release_manifest={'source_run_id':'run'})
    conn.cursor.assert_not_called()


def test_insert_failure_exits_transaction_with_exception_and_no_ledger():
    pool, conn = database()
    conn.cursor.return_value.__enter__.return_value.executemany.side_effect = RuntimeError('storage failure')
    with pytest.raises(RuntimeError):
        import_prepared(pool,prepared(),release_manifest={'source_run_id':'run'})
    assert conn.execute.call_count == 3
    assert conn.transaction.return_value.__exit__.call_args.args[0] is RuntimeError
