"""Shared fixtures. ``local_pg`` runs a throwaway local PostgreSQL cluster.

The cluster lives in a temporary directory, listens only on a Unix socket and is
stopped at session end; it never touches Lakebase. Tests using it are skipped
when PostgreSQL server binaries (initdb, pg_ctl) are not installed.
"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

import pytest

STEWARD = Path(__file__).parents[2] / 'apps/steward'
sys.path.insert(0, str(STEWARD))


@pytest.fixture(scope='session')
def local_pg():
    initdb, pg_ctl = shutil.which('initdb'), shutil.which('pg_ctl')
    if not initdb or not pg_ctl:
        pytest.skip('PostgreSQL server binaries not installed')
    # Short path: Unix socket paths are limited to ~100 bytes.
    root = Path(tempfile.mkdtemp(prefix='stw-pg-', dir='/tmp'))
    data, sock = root / 'data', root / 'sock'
    sock.mkdir()
    subprocess.run([initdb, '-D', str(data), '-U', 'steward', '-A', 'trust', '--no-sync', '-E', 'UTF8'],
                   check=True, capture_output=True)
    subprocess.run([pg_ctl, '-D', str(data), '-l', str(root / 'log'), '-w', 'start', '-o',
                    f"-k {sock} -c listen_addresses='' -c fsync=off -p 54329"],
                   check=True, capture_output=True)
    try:
        yield {'host': str(sock), 'port': 54329, 'user': 'steward', 'dbname': 'postgres'}
    finally:
        subprocess.run([pg_ctl, '-D', str(data), '-m', 'immediate', 'stop'], capture_output=True)
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def steward_db(local_pg):
    """A fresh database with schema.sql applied, and a pool bound to it."""
    import psycopg
    from psycopg_pool import ConnectionPool
    name = 'steward_' + os.urandom(4).hex()
    with psycopg.connect(**local_pg, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE {name}')
    info = {**local_pg, 'dbname': name}
    pool = ConnectionPool(kwargs=info, min_size=1, max_size=3, open=True)
    with pool.connection() as conn:
        conn.execute((STEWARD / 'schema.sql').read_text())
    try:
        yield pool
    finally:
        pool.close()
        with psycopg.connect(**local_pg, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE {name} WITH (FORCE)')
