# Guest Identity Steward App

## Audience

Larkhaven data stewards and CRM team.

## Experience

- Search for guests
- Inspect source identities as a graph
- Explain match evidence and contradictions
- Approve or reject review candidates
- Split an incorrect cluster
- View provenance, consent and decision history
- View the resulting Gold guest profile

## Data Access

May read visible source, identity and Gold views and write stewardship decisions.
Must have no access to truth, difficulty cohorts or correctness labels.

## Technical Direction

The approved Agent + inspector prototype lives in `../operational-concepts`.
The FastAPI backend uses Lakebase for review state, queued agent requests and
decision history. The tool-calling agent uses Unity AI Gateway and MLflow tracing.
The responsive three-pane frontend, manual guest editor, agent review modes and
reviewed-Gold publication path are implemented and deployed. Golden-field
selections publish to `gold.reviewed_customer_profiles` with provenance.

## Data integration

Resolver release `demo-hybrid-v2-3` has been imported into the demo Lakebase
project: 211 quarantined components containing 1,262 records. See
[IMPORT_RUNBOOK.md](IMPORT_RUNBOOK.md) for the repeatable import procedure and
[RESOLVER_CONTRACT.md](RESOLVER_CONTRACT.md) for the truth-blind source boundary.
Reviewed links and profiles publish to Unity Catalog. Snowflake read-back is
optional; see [`gold-interop/README.md`](../../gold-interop/README.md).

## Hero Requirement

Make evidence legible enough that the audience can understand why a tempting
household or corporate match was withheld.

## Review agent model

The agent calls the Unity Catalog model service `larkhaven_identity_demo.steward_ai.review_agent`
through Unity AI Gateway (Responses API). It routes to GPT-5.6 Sol and falls back to GPT-5.5, then
Claude Sonnet 5, on a 429 or 5xx. Routing is logged in `system.ai_gateway.usage`. To recreate it:

```bash
databricks ai-gateway create-model-service schemas/larkhaven_identity_demo.steward_ai review_agent \
  --json @apps/steward/model_service.json -p <profile>
# The app service principal needs USE_SCHEMA on steward_ai and EXECUTE on the service:
databricks grants update model_service larkhaven_identity_demo.steward_ai.review_agent \
  --json '{"changes":[{"principal":"<app-sp-client-id>","add":["EXECUTE"]}]}' -p <profile>
```
