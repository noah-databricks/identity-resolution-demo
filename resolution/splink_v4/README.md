# Splink v4 guest identity resolver (live)

The demo's live resolver. `./deploy.sh` builds the frozen release `splink-v4-release`; its
Gold projections are published to `<catalog>.gold`.

Truth-blind serverless resolver. Writes only to `larkhaven_identity_demo.resolution_splink_v4`
(optionally under a table prefix such as `ood2_` for isolated out-of-distribution runs).
Design decisions and their development-split evidence are in `CHANGELOG_SPLINK_V4.md`
at the repository root (measured on the original build of the same generator).

## Stages

1. `source`: read-only projection of the federated source contract (never alters the
   Snowflake connection), immutable content history, normalisation, source-default DOB
   profile, `contact_base`.
2. `profile`: observed contact-sharing profile. A contact is shared only on direct
   evidence that different people use it (two valid, mutually incompatible DOBs), or a
   role mailbox. No record-count rule: regulars legitimately have many records.
3. `deterministic`: bounded exact/contact/name-context blocks; oversized blocks are
   refined (family name, then initial) instead of dropped.
4. `embeddings` + `ann`: Qwen3 512-d name/address vectors, AI Search indexes
   `splink_v4_*identity_{name,address}_idx`, top-20 neighbours for every record.
5. `train` / `score`: Splink 4.0.17 EM (no labels), external candidate scoring,
   pair features, policy decisions (`policy.py`).
6. `cluster`: constrained graph (DOB-compatibility veto, cannot-links, size bound),
   persistent IDs, survivorship, immutable frozen tables `frozen_*_<release>`.
7. `release`: Steward-importer operational snapshots, Gold-compatible projections and
   `release_manifests` row. The release stage itself publishes nothing; Gold is
   published separately by `gold-interop/publish_gold_splink_v4.sql`.

## Run

Development/OOD runs: `uv run python resolution/splink_v4/deploy.py --release-id ID [--stages ...] [--prefix ood2_ --source-table ...]`.
Frozen release: `./deploy.sh <profile>` at the repository root runs the `build` job in `deploy/`.
