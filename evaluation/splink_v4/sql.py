#!/usr/bin/env python3
"""Minimal SQL-warehouse runner for the bake-off harness.
usage: sql.py "SQL"  |  sql.py -f file.sql [-D key=value ...]  (statements split on lines ending ';;')
"""
import json, subprocess, sys, time
PROFILE = __import__("os").environ.get("DATABRICKS_CONFIG_PROFILE", "DEFAULT")
WAREHOUSE = __import__("os").environ["DATABRICKS_WAREHOUSE_ID"]

def api(method, path, body=None):
    cmd = ["databricks", "api", method, path, "--profile", PROFILE]
    if body is not None:
        cmd += ["--json", json.dumps(body)]
    return json.loads(subprocess.check_output(cmd))

def run(sql, quiet=False):
    r = api("post", "/api/2.0/sql/statements", {"warehouse_id": WAREHOUSE, "statement": sql,
        "wait_timeout": "50s", "on_wait_timeout": "CONTINUE", "format": "JSON_ARRAY", "disposition": "INLINE"})
    sid = r["statement_id"]
    while r["status"]["state"] in ("PENDING", "RUNNING"):
        time.sleep(4)
        r = api("get", f"/api/2.0/sql/statements/{sid}")
    if r["status"]["state"] != "SUCCEEDED":
        raise RuntimeError(f"{r['status']}\n--- SQL ---\n{sql[:3000]}")
    cols = [c["name"] for c in r.get("manifest", {}).get("schema", {}).get("columns", [])]
    rows = (r.get("result") or {}).get("data_array") or []
    nxt = (r.get("result") or {}).get("next_chunk_internal_link")
    while nxt:
        c = api("get", nxt); rows += c.get("data_array") or []; nxt = c.get("next_chunk_internal_link")
    return cols, rows

def show(cols, rows):
    print("\t".join(cols))
    for row in rows:
        print("\t".join("" if v is None else str(v) for v in row))

if __name__ == "__main__":
    args = sys.argv[1:]
    params = {}
    if args and args[0] == "-f":
        text = open(args[1]).read()
        for a in args[2:]:
            if a.startswith("-D"): continue
            k, v = a.split("=", 1); params[k] = v
        for k, v in params.items():
            text = text.replace("{{" + k + "}}", v)
        stmts = [s.strip() for s in text.split(";;") if s.strip() and not all(l.strip().startswith("--") or not l.strip() for l in s.strip().splitlines())]
        for i, s in enumerate(stmts):
            t0 = time.time(); cols, rows = run(s)
            head = s.strip().splitlines()[0][:100]
            print(f"-- [{i+1}/{len(stmts)}] {time.time()-t0:.0f}s {head}", file=sys.stderr)
            if rows and cols: show(cols, rows)
    else:
        show(*run(args[0]))
