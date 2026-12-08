# Larkhaven guest identity resolution

Explainable, governed guest identity resolution on Databricks, with a steward
review app and golden records that survive the next release.

Larkhaven Hospitality is a fictional restaurant and bar group. Its guests are
spread across six systems (bookings, ordering, ticketing, events, POS and
tokenised payments), so one person shows up as several partial records with
typos, nicknames, work and personal emails, and changed phone numbers. This repo
resolves those records into one customer master on Databricks, refuses
dangerous false merges, routes the uncertain cases to a human steward, and keeps
the steward's decisions through every rebuild. All data is synthetic.

```bash
./deploy.sh <databricks-cli-profile>
```

That builds everything from nothing in one workspace and prints the two app URLs.
See [`deploy/README.md`](deploy/README.md) for prerequisites and options.

## What you can show

1. **Matching you can explain.** The presenter app walks through the nine stages
   a pair goes through: encode, place, retrieve candidates (deterministic blocks
   plus AI Search nearest neighbours), compare fields, score with Splink, apply a
   small readable safety policy, and resolve the graph. Every number on screen
   comes from the release that was just built.
2. **Preferred names.** Emily Zhang (POS) and 张雨桐 (events, Yutong Zhang) link,
   although the Splink model alone scores the pair low. A governed rule (shared
   personal contact plus the same valid birth date) links it, and the evidence
   says which rule fired.
3. **Dangerous non-matches.** A shared corporate contact and a parent/child
   household look tempting; a valid birth-date conflict keeps them apart.
4. **No guessing.** A sparse booking with a name typo and no contact stays its
   own guest instead of being merged on thin evidence.
5. **Steward in the loop.** The Steward app opens each uncertain case with a
   plain reason for review. An agent (Unity AI Gateway, traced in MLflow) proposes
   a decision; the steward confirms, splits or merges, and picks golden field
   values. Decisions land in Lakebase and publish to Delta Gold tables.
6. **Golden records that persist.** Each guest keeps one ID through merge, split,
   unmerge and re-merge. The guest page shows every surviving value with its
   source and the rule that chose it (most trusted source, most recent, steward
   choice), the contributing records and the history. Re-run the resolver and the
   steward's decisions still win: the case does not come back, the ID does not
   change.

## Architecture

```text
Synthetic generator v4.1 (serverless job)        truth.* (restricted answer key)
        |
<catalog>.source.source_identity_records         (or a Snowflake-federated table)
        |
Splink v4 resolver, serverless job larkhaven-identity-build
  source -> profile -> deterministic blocks + AI Search ANN -> Splink 4 scoring
  -> safety policy -> constrained graph -> frozen release snapshot
        |                                   |
        |                                   v
        |                     Steward app (Databricks App + Lakebase review queue,
        |                     agent review via Unity AI Gateway, survivorship,
        |                     persistent guest IDs)
        v                                   |
<catalog>.gold  <---------------------------+ publish_reviews.py
  customer_master, customer_identity_links, match_evidence,
  reviewed_customer_identity_links, reviewed_customer_profiles,
  reviewed_customer_id_aliases, steward_decision_events
        |
Re-cluster job honours published steward decisions on the next release
Optional: Snowflake reads Gold through Unity Catalog Iceberg REST
```

## Databricks products used

Unity Catalog, serverless Lakeflow Jobs, AI Search (vector search), Databricks
Apps, Lakebase, Unity AI Gateway (model service with fallbacks), MLflow tracing,
Databricks SQL, Delta Lake. Optional: Lakehouse Federation to Snowflake and UC
Iceberg REST for Snowflake read-back.

## Repository layout

| Path | What it is |
|---|---|
| `deploy.sh`, `deploy/` | One bundle and one script for the whole install |
| `synthetic-data/` | Deterministic generator built from public Australian name and locality distributions, with realism gates |
| `resolution/splink_v4/` | The resolver: blocking, embeddings, Splink training and scoring, policy, graph, release, steward-aware re-clustering |
| `evaluation/splink_v4/` | Hidden-label evaluation and gates (the resolver never sees `truth`) |
| `apps/steward/` | Steward app (FastAPI + static UI), Lakebase schema, importers, reset |
| `apps/identity-presenter/`, `apps/match-explainer-concepts/` | Presenter app and the source it is synced from |
| `contracts/` | Data contracts between generator, resolver, evaluator and app |
| `gold-interop/`, `snowflake/` | Optional Snowflake source and Gold read-back |
| `tests/` | Generator, resolver and Steward app tests |

## Tests

```bash
uv run --group dev pytest                                  # generator + resolver
uv run --project apps/steward pytest tests/steward         # Steward app (local PostgreSQL tests need initdb/pg_ctl)
(cd apps/identity-presenter && uv run --group dev pytest)  # presenter app
python3 apps/identity-presenter/sync_presenter.py --check  # presenter static copy has no drift
```

## Reset after a demo

```bash
uv run --project apps/steward python apps/steward/reset_demo.py \
  --profile <profile> --warehouse-id <warehouse-id> --apply
```

## Honest limits

- Precision-first by design: the policy prefers sending a pair to review over
  merging it. Out-of-distribution recall is well below in-distribution recall;
  quote both.
- Recall is bounded by candidate generation and by name-only record pairs with no
  postcode, contact or birth date.
- Databricks Apps are for internal users. A customer-facing review loop would put
  its own front end over the same Lakebase tables, model service and Unity
  Catalog permissions.
