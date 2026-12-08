# Deploy the whole demo

```bash
./deploy.sh <databricks-cli-profile>
```

That builds everything from nothing in the target workspace and prints the two app URLs.
The first run takes about 1.5 hours, mostly the embedding and AI Search stages. Rerun it any
time: every step is idempotent.

```bash
./deploy.sh <profile> --skip-build   # redeploy apps and re-import an existing release (minutes)
```

## Prerequisites

- Databricks CLI 1.17 or later, authenticated: `databricks auth login -p <profile>`
- `uv`, `jq` and `node` on your machine
- A workspace with:
  - Unity Catalog with default storage, where you can create catalogs
  - serverless jobs and SQL warehouses
  - AI Search
  - Lakebase
  - Databricks Apps
  - the `system.ai` GPT-5.6 Sol, GPT-5.5 and Claude Sonnet 5 models

Use a workspace that has existed for at least a day. On a brand-new Default Storage
workspace, serverless jobs can fail at random to read their own bundle files
(`OSError: [Errno 5]`, 403 "Server Side Encryption with Customer provided keys"),
while the Workspace API reads the same files fine. Redeploying does not help; an older
workspace does.

The catalog defaults to `larkhaven_identity_demo`; set `CATALOG=<name>` to use an existing
catalog instead (`CATALOG=my_catalog ./deploy.sh <profile>`). The schema names inside it
are fixed, so deploy one copy per catalog.

## What gets created

| Resource | Name |
|---|---|
| Catalog and schemas | `larkhaven_identity_demo`: `source`, `truth`, `reference`, `resolution_splink_v4`, `gold`, `steward_ai` |
| AI Search endpoint | `larkhaven-identity-search` |
| SQL warehouse | `larkhaven-identity-demo` (2X-Small, serverless, auto-stop 10 min) |
| Lakebase project | `larkhaven-steward` |
| Unity AI Gateway model service | `larkhaven_identity_demo.steward_ai.review_agent` (GPT-5.6 Sol, falling back to GPT-5.5, then Claude Sonnet 5) |
| MLflow experiment | `/Users/<you>/larkhaven-steward-review-agent` |
| Job | `larkhaven-identity-build` |
| Apps | `larkhaven-steward`, `larkhaven-identity-presenter` |

## What `deploy.sh` does

1. `bundle deploy`: creates the resources above.
2. `bundle run build` runs the build job:
   - generates the synthetic guest records and ground truth
   - validates their realism
   - runs the Splink v4 pipeline: source, profile, blocking, embeddings with AI Search, training, scoring, clustering, frozen release
   - publishes Gold as managed Iceberg-readable tables
3. Starts the Steward app, which creates its Lakebase schema.
4. Imports the release into the Steward review queue, then imports the graph review context.
5. Shares Lakebase table ownership with the app's service principal.
6. Regenerates the explainer's release evidence from this workspace and redeploys. If
   extraction fails, the explainer keeps the evidence committed in the repo, and a warning
   is printed.
7. Starts both apps and prints their URLs.

## Reading from Snowflake instead

By default the resolver reads the generated UC table
`larkhaven_identity_demo.source.source_identity_records`. To demo Snowflake federation:

1. Load the source records into Snowflake with `snowflake/load_to_snowflake.py`.
2. Create a Snowflake connection and a foreign catalog, e.g. `larkhaven_snowflake`.
3. Deploy with the federated table as the source:

   ```bash
   SOURCE_TABLE=larkhaven_snowflake.identity.source_identity_records ./deploy.sh <profile>
   ```

To let Snowflake read Gold back over Iceberg, follow `gold-interop/README.md`. It needs a
service principal with OAuth and a Snowflake catalog integration.

## Reset and teardown

- Reset the review queue: `uv run --project apps/steward python apps/steward/reset_demo.py --profile <p> --warehouse-id <id> --apply`
- Remove everything except the catalog: `cd deploy && databricks bundle destroy -p <profile>`.
  The catalog has `prevent_destroy`; drop it by hand if you really mean to.
