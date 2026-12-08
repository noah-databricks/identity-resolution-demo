# Contracts

## Purpose

Define interfaces between independently implemented workstreams before code is
written. These contracts are the only information that should cross the generator,
resolver, evaluator and App boundaries.

## Required Contracts

- Visible Snowflake source schemas
- Normalized identity-record schema
- Candidate evidence schema
- Frozen prediction schema
- Steward decision schema
- Gold customer-product schema
- Hidden truth-map schema
- Evaluation-result schema

## Rules

- Visible contracts must never include truth IDs, corruption labels or difficulty.
- Source-local IDs must be opaque and contain no cross-system signal.
- Contract changes require review of every downstream workstream.
- The prediction contract must include resolver version and decision provenance.

## Exit Criteria

All schemas, keys, nullability, ownership and allowed consumers are documented and
approved before implementation worktrees are created.

## Frozen contracts

- `source_identity_records.yml` is the only identity projection visible to the
  resolver and Snowflake federation layer.
- `frozen_predictions.yml` is immutable input to hidden evaluation.
- `hidden_truth.yml` defines the restricted answer key and hard-negative cases.
- `evaluation_release.yml` defines the v2 quality, candidate-recall, seven-scenario,
  baseline, repeatability and Snowflake-read release semantics.
- `pipeline_artifact_manifest.yml` freezes canonical source, search, candidate,
  decision and Gold hashes so two end-to-end runs can be compared literally.

CI treats extra resolver-visible columns and forbidden truth-like names as a
security failure, not a schema-evolution convenience.
