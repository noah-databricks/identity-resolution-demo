"""Import the active release's identity context into Lakebase. Dry-run by default.

Operator-only and read-only against Databricks. Golden records, history and
unmerge need more than the review cases: every source record with its resolver
guest ID, when each ID was issued, the resolver's identity history and aliases,
the survivorship rules and source priorities, and the steward decisions an
earlier release carried forward. This reads them from the release's own tables
(pinned snapshots where the manifest pins them) and writes the release-keyed
``release_*`` tables in schema.sql in one transaction. Case payloads,
fingerprints and review state are not touched; reset leaves the rows alone.
Re-running replaces the release's rows.

Usage (from the repository root):
  uv run --project apps/steward python apps/steward/import_identity_context.py \\
    --profile <profile> --warehouse-id <id> [--apply]
"""
import argparse
import json
import time

import requests
from psycopg.types.json import Jsonb

from dataclasses import asdict
from domain import InvalidDecision
from source_adapter import source_record

SEARCH_FIELDS = ('name', 'given_name', 'family_name', 'email', 'phone')


def bulk(workspace, warehouse_id, sql):
    """Rows of one query as dicts, via bounded external-link chunks."""
    from databricks.sdk.service.sql import Disposition, Format
    api = workspace.statement_execution
    response = api.execute_statement(warehouse_id=warehouse_id, statement=sql, wait_timeout='10s',
                                     disposition=Disposition.EXTERNAL_LINKS, format=Format.JSON_ARRAY)
    deadline = time.monotonic() + 600
    while response.status.state.value in ('PENDING', 'RUNNING'):
        if time.monotonic() >= deadline:
            api.cancel_execution(response.statement_id)
            raise InvalidDecision('Identity context query timed out')
        time.sleep(1)
        response = api.get_statement(response.statement_id)
    if response.status.state.value != 'SUCCEEDED':
        raise InvalidDecision(f'Identity context query failed: {response.status.error.message if response.status.error else ""}')
    if response.manifest.truncated:
        raise InvalidDecision('Identity context result truncated')
    names = [c.name for c in response.manifest.schema.columns]
    for chunk_info in response.manifest.chunks or []:
        chunk = api.get_statement_result_chunk_n(response.statement_id, chunk_info.chunk_index)
        for link in chunk.external_links or []:
            if not link.external_link.startswith('https://'):
                raise InvalidDecision('Invalid external result chunk')
            # Never attach Databricks OAuth to a storage URL.
            with requests.get(link.external_link, headers=link.http_headers or {},
                              timeout=(15, 120), allow_redirects=False) as result:
                if result.status_code != 200:
                    raise InvalidDecision('Identity context chunk download failed')
                for values in result.json():
                    yield dict(zip(names, values))


def table_exists(workspace, name):
    try:
        workspace.tables.get(name)
        return True
    except Exception:
        return False


def read_release(workspace, warehouse_id, manifest):
    run = manifest.source_run_id
    sources, mappings = manifest.snapshots['sources'], manifest.snapshots['mappings']
    schema = mappings['table'].rsplit('.', 1)[0]
    from import_release import SOURCE_COLUMNS
    records = {}
    for row in bulk(workspace, warehouse_id, f"""SELECT m.customer_id, {', '.join('s.' + c for c in SOURCE_COLUMNS)}
          FROM {mappings['table']} VERSION AS OF {mappings['version']} m
          JOIN {sources['table']} VERSION AS OF {sources['version']} s USING (record_key)
          WHERE m.resolution_run_id = '{run}'"""):
        customer = row.pop('customer_id')
        records[row['record_key']] = (customer, asdict(source_record(row)))
    if len(records) != mappings['row_count']:
        raise InvalidDecision('Identity context records differ from the pinned mapping')
    guests = {c for c, _ in records.values()}
    ids = {r['customer_id']: r['created_at'] for r in bulk(workspace, warehouse_id,
           f'SELECT customer_id, created_at FROM {schema}.customer_id_registry')
           if r['customer_id'] in guests}
    history = [r for r in bulk(workspace, warehouse_id,
               f'SELECT record_key, customer_id, release_id, valid_from, valid_to FROM {schema}.identity_history')
               if r['record_key'] in records]
    aliases = list(bulk(workspace, warehouse_id,
                        f'SELECT retired_customer_id, surviving_customer_id, release_id FROM {schema}.customer_id_alias'))
    rules = {r['field']: r['ordering'] for r in bulk(workspace, warehouse_id,
             f'SELECT field, ordering FROM {schema}.survivorship_rules')}
    priorities = {r['source_system']: int(r['priority']) for r in bulk(workspace, warehouse_id,
                  f'SELECT source_system, priority FROM {schema}.source_priorities')}
    carried, pins, steward_aliases = {}, [], []
    if table_exists(workspace, f'{schema}.steward_carry'):
        carried = {r['record_key']: r for r in bulk(workspace, warehouse_id,
                   f"SELECT * FROM {schema}.steward_carry WHERE release_id = '{run}'")}
    if table_exists(workspace, f'{schema}.steward_pins_applied'):
        pins = list(bulk(workspace, warehouse_id,
                         f"SELECT * FROM {schema}.steward_pins_applied WHERE release_id = '{run}'"))
    if table_exists(workspace, f'{schema}.steward_alias_applied'):
        steward_aliases = list(bulk(workspace, warehouse_id,
                                    f"SELECT * FROM {schema}.steward_alias_applied WHERE release_id = '{run}'"))
    provenance = {'mapping_snapshot': f"{mappings['table']}@v{mappings['version']}",
                  'source_snapshot': f"{sources['table']}@v{sources['version']}",
                  'registry': f'{schema}.customer_id_registry', 'history': f'{schema}.identity_history',
                  'aliases': f'{schema}.customer_id_alias', 'rules': f'{schema}.survivorship_rules',
                  'priorities': f'{schema}.source_priorities', 'derived_by': 'import_identity_context.py'}
    return {'records': records, 'ids': ids, 'history': history, 'aliases': aliases,
            'steward_aliases': steward_aliases, 'rules': rules, 'priorities': priorities,
            'carried': carried, 'pins': pins, 'provenance': provenance}


def search_text(record):
    return ' '.join(str(record[f]) for f in SEARCH_FIELDS if record.get(f)).lower()


def carried_detail(row):
    return {k: row.get(k) for k in ('decision_source_run_id', 'case_id', 'decision_id', 'reviewed_by', 'action')}


def run(pool, context, manifest, *, apply=False):
    release = manifest.source_run_id
    with pool.connection() as conn, conn.transaction():
        case_of = {r[0]: r[1] for r in conn.execute(
            "SELECT rec->>'record_key', case_id FROM larkhaven_steward.review_cases, "
            "jsonb_array_elements(payload->'records') rec WHERE source_run_id=%s", (release,)).fetchall()}
        missing = set(case_of) - set(context['records'])
        if missing:
            raise InvalidDecision(f'{len(missing)} case records are absent from the release mapping')
        summary = {'release': release, 'records': len(context['records']),
                   'guests': len({c for c, _ in context['records'].values()}),
                   'case_records': len(case_of), 'guest_ids': len(context['ids']),
                   'history_rows': len(context['history']), 'resolver_aliases': len(context['aliases']),
                   'steward_aliases': len(context['steward_aliases']),
                   'carried_records': len(context['carried']), 'carried_pins': len(context['pins']),
                   'rules': context['rules'], 'priorities': context['priorities'], 'applied': apply}
        if not apply:
            return summary
        for table in ('release_guest_records', 'release_guest_ids', 'release_identity_history',
                      'release_guest_aliases', 'release_guest_pins', 'release_identity_config'):
            conn.execute(f'DELETE FROM larkhaven_steward.{table} WHERE source_run_id=%s', (release,))
        with conn.cursor() as cursor:
            with cursor.copy('COPY larkhaven_steward.release_guest_records '
                             '(source_run_id, record_key, customer_id, case_id, record, search_text, carried) '
                             'FROM STDIN') as copy:
                for key, (customer, record) in sorted(context['records'].items()):
                    carry = context['carried'].get(key)
                    copy.write_row((release, key, customer, case_of.get(key), json.dumps(record),
                                    search_text(record), json.dumps(carried_detail(carry)) if carry else None))
            with cursor.copy('COPY larkhaven_steward.release_guest_ids (source_run_id, customer_id, created_at) '
                             'FROM STDIN') as copy:
                for customer, created in sorted(context['ids'].items()):
                    copy.write_row((release, customer, created))
            with cursor.copy('COPY larkhaven_steward.release_identity_history '
                             '(source_run_id, record_key, customer_id, release_id, valid_from, valid_to) '
                             'FROM STDIN') as copy:
                for r in context['history']:
                    copy.write_row((release, r['record_key'], r['customer_id'], r['release_id'],
                                    r['valid_from'], r['valid_to']))
            cursor.executemany(
                'INSERT INTO larkhaven_steward.release_guest_aliases VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                # Steward-retired IDs are also in the resolver's alias registry; insert them
                # first so they keep their steward attribution.
                [(release, r['retired_customer_id'], r['surviving_customer_id'], r['release_id'], 'steward',
                  Jsonb({k: r.get(k) for k in ('decision_source_run_id', 'case_id', 'decision_id', 'reviewed_by')}))
                 for r in context['steward_aliases']] +
                [(release, r['retired_customer_id'], r['surviving_customer_id'], r['release_id'], 'resolver', None)
                 for r in context['aliases']])
            cursor.executemany(
                'INSERT INTO larkhaven_steward.release_guest_pins VALUES (%s,%s,%s,%s,%s)',
                [(release, r['customer_id'], r['field_name'], r['record_key'],
                  Jsonb({k: r.get(k) for k in ('decision_source_run_id', 'decision_id', 'reviewed_by')}))
                 for r in context['pins']])
        conn.execute('INSERT INTO larkhaven_steward.release_identity_config (source_run_id, rules, priorities, provenance) '
                     'VALUES (%s,%s,%s,%s)', (release, Jsonb(context['rules']), Jsonb(context['priorities']),
                                              Jsonb(context['provenance'])))
        written = conn.execute('SELECT count(*) FROM larkhaven_steward.release_guest_records WHERE source_run_id=%s',
                               (release,)).fetchone()[0]
        if written != len(context['records']):
            raise InvalidDecision('Identity context rows differ from the release; rolled back')
        summary['written'] = written
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--profile', required=True)
    parser.add_argument('--warehouse-id', required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    from databricks.sdk import WorkspaceClient
    from lakebase import create_operator_pool
    from reset_demo import active_manifest
    workspace = WorkspaceClient(profile=args.profile)
    pool = create_operator_pool(args.profile)
    pool.open(wait=True)
    try:
        manifest = active_manifest(pool)
        context = read_release(workspace, args.warehouse_id, manifest)
        print(json.dumps(run(pool, context, manifest, apply=args.apply), indent=2, default=str))
    finally:
        pool.close()


if __name__ == '__main__':
    main()
