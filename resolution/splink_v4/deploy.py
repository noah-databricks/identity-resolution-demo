"""Selective v4 deployment of the resolver package as a serverless one-time run.

Never redeploys the v2/v3 bundles or the App and never publishes Gold. The frozen
release path is the bundle in ``bundles/splink-v4``; this script is for development
runs and isolated out-of-distribution runs (``--prefix``).
"""

import argparse
import json
import subprocess
from pathlib import Path

PROFILE = __import__("os").environ.get("DATABRICKS_CONFIG_PROFILE", "DEFAULT")
BASE = __import__("os").environ.get("SPLINK_V4_WORKSPACE_DIR", "/Workspace/Shared/larkhaven-splink-v4")
REMOTE = BASE + "/resolution/splink_v4"
SCHEMA = "larkhaven_identity_demo.resolution_splink_v4"
SOURCE = "larkhaven_snowflake.identity.source_identity_records"
DEPENDENCIES = ["splink==4.0.17", "phonenumbers==9.0.14", "mlflow==3.1.4"]
PARENTS = {"profile": ["source"], "deterministic": ["source"], "embeddings": ["source"],
           "train": ["profile"], "ann": ["embeddings", "deterministic"],
           "score": ["ann", "train", "profile"], "cluster": ["score"], "release": ["cluster"]}
ORDER = ["source", "profile", "deterministic", "embeddings", "train", "ann", "score", "cluster", "release"]


def cli(*args):
    return subprocess.check_output(["databricks", *args, "--profile", PROFILE], text=True)


def upload():
    root = Path(__file__).resolve().parents[2]
    for directory, notebooks in ((root / "resolution/splink_v4", {"run.py"}),
                                 (root / "evaluation/splink_v4", {"evaluate.py"})):
        remote = BASE + "/" + str(directory.relative_to(root))
        cli("workspace", "mkdirs", remote)
        for path in sorted(directory.iterdir()):
            if path.suffix not in {".py", ".sql"} or path.name == "deploy.py":
                continue
            notebook = path.name in notebooks
            extra = ["--language", "PYTHON"] if notebook else []
            cli("workspace", "import", remote + "/" + (path.stem if notebook else path.name),
                "--file", str(path), "--format", "SOURCE" if notebook else "RAW", "--overwrite", *extra)


def spec(stages, release_id, prefix="", source_table=SOURCE, run_name=None, evaluation=None):
    params = {"release_id": release_id, "schema": SCHEMA, "prefix": prefix,
              "source_table": source_table, "job_run_id": "{{job.run_id}}"}
    tasks = []
    for stage in stages:
        task = {"task_key": stage, "environment_key": "splink", "timeout_seconds": 10800,
                "notebook_task": {"notebook_path": REMOTE + "/run",
                                  "base_parameters": {"stage": stage, **params}}}
        if stage == "ann":
            task.update({"max_retries": 1, "min_retry_interval_millis": 30000})
        parents = [x for x in PARENTS.get(stage, []) if x in stages]
        if parents:
            task["depends_on"] = [{"task_key": x} for x in parents]
        tasks.append(task)
    if evaluation:
        task = {"task_key": "evaluate", "environment_key": "splink", "timeout_seconds": 10800,
                "notebook_task": {"notebook_path": BASE + "/evaluation/splink_v4/evaluate",
                                  "base_parameters": {"release_id": release_id, "prefix": prefix, **evaluation}}}
        if stages:
            task["depends_on"] = [{"task_key": stages[-1]}]
        tasks.append(task)
    return {"run_name": run_name or f"larkhaven-splink-v4-{release_id}", "tasks": tasks,
            "environments": [{"environment_key": "splink",
                              "spec": {"client": "4", "dependencies": DEPENDENCIES}}]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stages", default=",".join(ORDER[:-1]))
    parser.add_argument("--release-id", required=True)
    parser.add_argument("--prefix", default="")
    parser.add_argument("--source-table", default=SOURCE)
    parser.add_argument("--evaluate", default="", help="evaluation mode: development|holdout|ood1|ood2|none")
    parser.add_argument("--eval-args", default="{}", help="extra evaluation widgets as JSON")
    parser.add_argument("--upload-only", action="store_true")
    args = parser.parse_args()
    upload()
    if args.upload_only:
        return
    stages = [s for s in ORDER if s in args.stages.split(",")] if args.stages else []
    evaluation = None
    if args.evaluate:
        evaluation = {"mode": args.evaluate, **json.loads(args.eval_args)}
    print(cli("jobs", "submit", "--no-wait", "--json",
              json.dumps(spec(stages, args.release_id, args.prefix, args.source_table, evaluation=evaluation))))


if __name__ == "__main__":
    main()
