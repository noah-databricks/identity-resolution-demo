# Splink v4 changelog (development-split evidence only)

Every number below was measured on the **development split** (42,665 people / 105,267
records) using `larkhaven_identity_demo.evaluation_splink_v4.dev_truth`, a view that
exposes development labels only. Holdout, OOD-1 and OOD-2 labels were never used for
any decision. Iteration metrics are in `evaluation_splink_v4.runs` (mode=development).

## Plumbing (no identity logic)

- P1 Namespaced tables (`catalog.schema.` + optional prefix) so OOD runs stay isolated
  in the one permitted resolver schema; AI Search indexes named `splink_v4_*`.
- P2 Read-only federation: v4 never runs `ALTER CONNECTION` (v3 renewed the credential).
- P3 Profile-independent retrieval: every record queries ANN (v3 queried ~92% of
  records anyway) and deterministic blocks read `contact_base`, so contact-profile
  changes never require retrieval to be re-run.
- P4 Model key includes a hash of `model.py`, so a changed specification can never
  reuse an old fitted artifact.

- P5 Schema boundary. The v4 resolver writes only `resolution_splink_v4` (`run.py`
  asserts the schema; `deploy.py` and the bundle hard-code it). The v4 resolver code
  path never reads `evaluation_splink_v4`, `truth`, `ood*_truth` (static test
  `test_resolver_is_truth_blind_and_never_alters_federation`). The pipeline tables in
  `evaluation_splink_v4` (candidate_pairs, ann_candidate_hits, contact_prevalence,
  blocking_keys, `__splink__*`, ...) were written by the **frozen v3-val8 baseline**
  run 208829023831690 (task runs 144608353610054 source, 914561752879200
  deterministic, 245318079284941 ann; confirmed via DESCRIBE HISTORY job.runId),
  which deliberately lives in the restricted schema so it cannot collide with v4's
  table names. No v4 resolver output is in the evaluation schema.

- P6 Candidate generation: blocks above the 50-record compute bound are refined by
  family name, then given initial, instead of being dropped (v3 dropped a regular's
  whole personal-email block once it exceeded 50 records). Dev candidate recall 0.922
  (<=8-record people 0.973).

## Identity logic changes (each justified on the development split)

C1 (dev-1) Contact-sharing profile `observed-dob-conflict` replaces v3's
`dob_count>1 OR name_count>8 OR record_count>30`. Dev evidence over contacts whose
records are all development: the v3 rule flagged 78 genuinely single-person emails
(2,562 records) and 61 phones as shared, all regulars (record/name counts), while
"two valid DOBs that are not a day/month swap" flagged 35 emails / 43 phones, every
one truly multi-person (zero false flags). No record-count threshold remains.

C2 (dev-1) DOB compatibility: a day/month swap is an entry variant, not a
contradiction. Dev deterministic candidates with two valid DOBs: 139 same-person
swaps / 0 different-person swaps; one-digit year/day differences 0 same / 7
different, so they stay contradictions. Genuine conflicts remain a hard reject and a
graph cannot-link (0 same-person pairs among 4,140 conflicting pairs).

C3 (dev-1) Name-variant-aware contact rule. Given names compared as EXACT / NICKNAME
(general English nickname groups, `nicknames.py`) / PREFIX / TYPO (one edit, two for
long names) / INITIAL / CONFLICT. Dev contact pairs (one personal contact, no DOB):
names compatible 111,035 same / 86 different; given+family both conflicting 0 / 471
(-> REJECT + cannot-link `SHARED_CONTACT_DIFFERENT_PEOPLE`); both personal email and
phone match: 0 different-person pairs at any name state.

C4 (dev-1) Graph g1: DOB-compatibility veto, cannot-links only on direct
contradictions, 100-record bound (dev: 47 people with 51-60 records hold 72,798 of
405,679 dev true pairs, which a 50 bound caps). v3's SHARED_CONTEXT cannot-link is
removed (dev-0: 47,655 same-person pairs rejected as SHARED_CONTEXT_NOT_IDENTITY).

C5 (dev-2) Contact-free corroboration: exact full name + compatible DOB -> AUTO
(dev 4,291 same / 7 different); exact full name + same home address + postcode ->
AUTO (14,502 / 76); same DOB + same surname + different first name (twins/siblings
pattern) -> REJECT (dev-1 review pairs 134 same / 255 different), given CONFLICT variant also a
cannot-link; different first name at the same address -> REJECT (dev-1 review 4 / 83).

C6 (dev-3) Name + full address only when no personal-contact conflict. Dev: no
conflict 14,371 same / 37 different; one contact differs 131 / 30 (not auto); both
differ 0 / 9 (REJECT). Hard negatives auto-protected 96.5% -> 98.4%.

C7 (dev-4) Household-pattern conflicts are rejected rather than queued: shared
personal contact with a different first name (dev 139 same / 70 different), same
name at the same address with a conflicting contact (130 / 30), different first name
with only model similarity (0 / 10). Simulated accept-every-review protection on dev
hard negatives: 396/431 -> 421/431.

C8 (export only, no identity effect) Steward importer bound: the release export
mirrors the importer's case formation (quarantined components joined by crossing
REVIEW pairs) and defers cases above 50 records / 1,225 pairs to
`operational_deferred_review_cases` with counts in the manifest metadata. Deferred
review pairs remain REVIEW in `match_decisions` and are counted by the evaluator.

## Development metrics per iteration (development split, reps=200)

| Iter | Commit | Change | Pair P | Pair R | B3 P | B3 R | <=8 pair P / R | Queue (records) | HN auto | HN accept-all |
|---|---|---|---|---|---|---|---|---|---|---|
| baseline v3-val8 (frozen code) | tag frozen/splink-v3-val8 | - | 0.9984 | 0.4839 | 0.9989 | 0.7420 | 0.9937 / 0.5744 | 17.5% | 97.2% | 80.5% |
| dev-0 | 5495dcc | v4 plumbing, v3 logic | 0.9984 | 0.4839 | 0.9989 | 0.7420 | 0.9937 / 0.5744 | 17.5% | 97.2% | 80.5% |
| dev-1 | 24894bc | C1-C4 | 0.9993 | 0.6451 | 0.9995 | 0.7783 | 0.9970 / 0.6100 | 13.8% | 99.8% | 81.7% |
| dev-2 | f6b11b2 | C5 | 0.9985 | 0.7590 | 0.9987 | 0.8360 | 0.9929 / 0.6959 | 1.9% | 96.5% | 91.2% |
| dev-3 | 47a12aa | C6 | 0.9989 | 0.7589 | 0.9990 | 0.8358 | 0.9949 / 0.6955 | 2.0% | 98.4% | 91.9% |
| dev-4 = rc1 | fd4148a / 510acfd | C7 | 0.9989 | 0.7589 | 0.9990 | 0.8358 | 0.9949 / 0.6955 | 1.4% | 98.4% | 97.2% |

dev-0 (v4 plumbing, v3 logic) and the separately run frozen baseline produce the same
development clusters (TP 196,302 / FP 311 pairs in both) from different candidate
tables (candidate recall 0.9216 vs 0.9196; 45,509 vs 45,441 REVIEW pairs), so the
v4 plumbing (P1-P6) is behaviour-neutral for v3 logic and all gains come from C1-C7.

## Holdout looks

| Look | Tag | Commit | Outcome |
|---|---|---|---|
| 1 | splink-v4-rc1 | 510acfd | 7/8 blocking gates pass; `seven_curated_scenarios` fails (typo_sparse_booking decided REJECT, expected REVIEW) |

Decision after look 1: no code change. The only failing item is one curated pair.
On development (curated pairs excluded) the pair shape "near-identical name and
address, no contact/DOB" has 16 candidate pairs in total (4 in the rejected
probability band, 3 same / 1 different): there is no evidence to design a rule on,
and v3's equivalent clause (SEMANTIC_CANDIDATE_REVIEW) was 32 same / 223 different on
dev-0. Lowering the review threshold to 0.2 was simulated on development: queue
5.07% of records (fails the 5% gate). Any remaining change would be fitted to one
test pair, so rc1 is frozen as the final candidate and looks 2-3 are unused.

## G1: gate revision after holdout look 1

- When: 2026-09-26, after holdout look 1 (taken 2026-09-25 13:33 UTC, eval
  `splink-v4-holdout-splink-v4-rc1-6b5ad0fe`). The revision was made after seeing the
  look 1 result; it is not a pre-registered gate.
- Who decided: the demo owner.
- What changed: the `seven_curated_scenarios` gate now accepts `typo_sparse_booking` when
  the pair is not auto-merged (decision REJECT or REVIEW, records not in the same
  cluster). The other six scenarios keep their exact expected decisions
  (`eval_lib.SCENARIO_ACCEPTED_DECISIONS`, `eval_lib.scenario_passed`). Gate names,
  thresholds and the seven-scenario count are unchanged.
- Why: both REJECT and REVIEW are safe outcomes for this pair (neither merges two
  records without a steward). The scenario is a sparse, contact-free booking with a name
  typo; keeping it as a separate customer is defensible, and the development evidence
  above gives no basis for a rule that would queue it.
- No resolver code changed (`git diff splink-v4-rc1 HEAD -- resolution` is empty); the
  change is in `evaluation/splink_v4/eval_lib.py` and the new `reassert_gates.py`
  (commit 6fee14c).
- Re-assertion, not a new look: `reassert_gates.py 1 --apply` re-applied the revised
  gates to look 1's stored summary (`evaluation_splink_v4.runs`). It ran no resolver,
  read no truth table and did not write `holdout_looks` (still 1 look used). Ledger row
  `evaluation_splink_v4.gate_reassertions` `reassert-2f53ab7f` (look 1, revision
  `g1-typo-sparse-not-auto-merged`, evaluator commit 6fee14c).

| Gate (blocking) | Look 1 as taken | Re-asserted under G1 |
|---|---|---|
| pairwise_precision_ge_0_995 | pass | pass |
| bcubed_precision_ge_0_995 | pass | pass |
| hard_negative_auto_ge_0_98 | pass | pass |
| hard_negative_accept_all_review_ge_0_95 | pass | pass |
| review_queue_le_5pct_records | pass | pass |
| zero_truth_visible_columns | pass | pass |
| repeat_identical_mapping_zero_new_aliases | pass | pass |
| seven_curated_scenarios | fail (6/7) | pass (7/7; typo_sparse_booking REJECT, not merged) |
| All blocking | 7/8 | 8/8 |

## Final candidate results (splink-v4-rc1, 510acfd)

Holdout (standard + challenge, 18,335 people / 45,380 records), look 1, reps=1000:
pairwise P 0.9997 [0.9995, 0.9998] R 0.7638 [0.7493, 0.7800]; B-cubed P 0.9995
[0.9993, 0.9997] R 0.8350 [0.8296, 0.8409]; <=8-record people pairwise P 0.9979 R 0.6925
[0.6803, 0.7034]; hard negatives 401/409 auto (98.04%), 395/409 accept-all (96.6%);
queue 2,141 records (1.42%); repeat identical, 0 aliases; leakage none; scenarios 6/7.
Frozen v3-val8 on the same holdout: pairwise P 0.9993 R 0.4705 [0.4398, 0.5066], B3 R
0.7369, <=8 R 0.5775, HN 96.1% / 82.6%, queue 17.5%.

OOD-2 (sealed, scored once after freezing, eval `splink-v4-ood2-splink-v4-rc1-ood2-008a8663`):
pairwise P 0.9977 [0.9970, 0.9984] R 0.3250 [0.3035, 0.3473]; B3 P 0.9988 R 0.6883;
<=8 P 0.9945 R 0.4742; HN auto 2,008/2,051 = 97.90% (below the 98% bar), accept-all
96.3%; queue 2.1%; candidate recall 0.841.
OOD-1 (contaminated; informational only): pairwise P 0.9972 R 0.3319; B3 P 0.9987 R
0.6913; HN 97.95% / 96.3% (frozen v3-val8 on OOD-1 in the bake-off: P 0.997 R 0.184).
