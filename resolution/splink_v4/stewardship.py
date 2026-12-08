"""Steward decisions published to Gold, as constraints on the next clustering run.

The Steward App's decisions reach Gold through ``apps/steward/publish_reviews.py``
(``gold.steward_decision_events``, ``gold.reviewed_customer_profiles``,
``gold.reviewed_customer_id_aliases``). A later resolver run honours them, the way
match/no-match assertions persist in MDM tools:

* records a steward put in one guest are must-linked, even across a DOB veto;
* records a steward put in different guests of one decision cannot link;
* the steward's guest IDs seed ID reconciliation, so they persist;
* the steward's golden-field choices win survivorship while their record stays;
* steward-retired IDs join the alias registry.

Only each case's latest non-deferral counts. When several releases decided the
same record, the newest release wins. Reads Gold only; writes nothing itself.
"""

from collections import defaultdict

# App golden-field names -> resolver survivorship fields (apps/steward/identity.py).
RESOLVER_FIELD = {
    "name": "full_name", "given_name": "given_name", "family_name": "family_name",
    "email": "personal_email", "phone": "personal_phone", "date_of_birth": "dob_usable",
    "address": "home_address", "work_email": "work_email", "work_phone": "work_phone",
    "work_address": "work_address", "company_name": "company_name",
}
EMPTY = {"groups": [], "memberships": {}, "forbidden": [], "aliases": [], "pins": [], "settled": {}}


def _gold(ns):
    return ns.split(".")[0] + ".gold."


def load(spark, ns, records):
    """Constraints from published steward decisions over the current ``records``.

    ``records`` is the set of record keys in this run. Returns EMPTY when nothing
    has been published.
    """
    gold = _gold(ns)
    if not spark.catalog.tableExists(gold + "steward_decision_events"):
        return dict(EMPTY)
    order = {}
    if spark.catalog.tableExists(f"{ns}release_manifests"):
        order = {r.release_id: str(r.created_at) for r in spark.sql(
            f"SELECT release_id, min(created_at) created_at FROM {ns}release_manifests GROUP BY 1").collect()}
    rows = spark.sql(f"""SELECT source_run_id, case_id, event_id, actor, action, memberships FROM (
        SELECT *, row_number() OVER (PARTITION BY source_run_id, case_id ORDER BY applied_case_version DESC) rn
        FROM {gold}steward_decision_events WHERE action <> 'DEFER') WHERE rn = 1""").collect()
    rows.sort(key=lambda r: (order.get(r.source_run_id, ""), r.source_run_id, r.case_id))
    settled = {}
    for row in rows:  # newest release last, so it wins
        for member in row.memberships:
            if member.record_key in records:
                settled[member.record_key] = {
                    "customer_id": member.customer_id, "decision_source_run_id": row.source_run_id,
                    "case_id": row.case_id, "decision_id": row.event_id, "reviewed_by": row.actor,
                    "action": row.action}
    by_decision = defaultdict(lambda: defaultdict(list))
    for key, s in settled.items():
        by_decision[s["decision_id"]][s["customer_id"]].append(key)
    groups, forbidden = [], []
    for guests in by_decision.values():
        parts = [sorted(keys) for _, keys in sorted(guests.items())]
        groups.extend(p for p in parts if len(p) > 1)
        for i, left in enumerate(parts):
            for right in parts[i + 1:]:
                forbidden.extend((a, b) for a in left for b in right)
    # Reviewed Gold holds the active release's decisions only; choices and aliases an
    # earlier run kept (steward_*_applied, latest release) carry forward with them.
    current = {s["decision_id"] for s in settled.values()}
    latest = None
    if spark.catalog.tableExists(f"{ns}steward_pins_applied"):
        found = spark.sql(f"SELECT release_id FROM {ns}steward_pins_applied GROUP BY 1").collect()
        latest = max((r.release_id for r in found), key=lambda r: (order.get(r, ""), r), default=None)
    aliases = {}
    if spark.catalog.tableExists(f"{ns}steward_alias_applied") and latest:
        for r in spark.table(f"{ns}steward_alias_applied").where(f"release_id='{latest}'").collect():
            aliases[r.retired_customer_id] = {"retired_customer_id": r.retired_customer_id,
                "surviving_customer_id": r.surviving_customer_id, "source_run_id": r.decision_source_run_id,
                "case_id": r.case_id, "decision_id": r.decision_id, "reviewed_by": r.reviewed_by}
    if spark.catalog.tableExists(gold + "reviewed_customer_id_aliases"):
        for r in spark.table(gold + "reviewed_customer_id_aliases").collect():
            aliases[r.retired_customer_id] = r.asDict()
    pins = {}
    if spark.catalog.tableExists(f"{ns}steward_pins_applied") and latest:
        for r in spark.table(f"{ns}steward_pins_applied").where(f"release_id='{latest}'").collect():
            if r.decision_id in current and r.record_key in records:
                pins[(r.customer_id, r.field)] = {"customer_id": r.customer_id, "field": r.field,
                    "app_field": r.field_name, "record_key": r.record_key, "decision_id": r.decision_id,
                    "reviewed_by": r.reviewed_by, "decision_source_run_id": r.decision_source_run_id}
    if spark.catalog.tableExists(gold + "reviewed_customer_profiles"):
        for r in spark.table(gold + "reviewed_customer_profiles").collect():
            field = RESOLVER_FIELD.get(r.field_name)
            if field and r.decision_id in current and r.chosen_record_key in records:
                pins[(r.guest_identity, field)] = {"customer_id": r.guest_identity, "field": field,
                    "app_field": r.field_name, "record_key": r.chosen_record_key, "decision_id": r.decision_id,
                    "reviewed_by": r.reviewed_by, "decision_source_run_id": r.source_run_id}
    aliases, pins = list(aliases.values()), list(pins.values())
    return {"groups": groups, "memberships": {k: s["customer_id"] for k, s in settled.items()},
            "forbidden": forbidden, "aliases": aliases, "pins": pins, "settled": settled}
