"""Resolve each SIM acceptance observation through the product's role-scoped claim reader."""
from collections import Counter
from contextlib import closing
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
import gzip
import json
import secrets
import sqlite3
import sys

import rfc8785

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from eaief.audit.claims import ClaimTraceReader, SQLiteTraceStore

BASE = ROOT / "evidence/isolated-development/20261130"
TENANT = "EAIEF-SIM"


def digest(raw):
    return sha256(raw).hexdigest()


def snapshot(folder):
    uri = (BASE / folder / "observations.sqlite").as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        cells = {}
        for task, variant, seed, request, response, receipt in db.execute(
                "SELECT task,variant,seed,request,response,observation FROM cells WHERE task LIKE 'T-AC-%'"):
            transport = json.loads(receipt)
            req = digest(request)
            resp = digest(response)
            assert (req, resp) == (transport["request_sha256"], transport["response_sha256"])
            cells[task, variant, seed] = dict(request=req, response=resp, receipt=digest(receipt))
    assert len(cells) == 18 * 42
    return cells


@lru_cache(maxsize=None)
def native_source(name, checksum):
    path = ROOT / name
    raw = path.read_bytes()
    assert digest(raw) == checksum
    return ([json.loads(line) for line in raw.splitlines()] if path.suffix == ".jsonl" else json.loads(raw))


def source_observations(case):
    sources = []
    for ref in case["sources"]:
        raw = native_source(ref["path"], ref["sha256"])
        rows = []
        for sample in ref["observed_rows"]:
            index = sample["row"] - 1
            if isinstance(raw, list):
                content = raw[index]
            else:
                # Scenario originals can contain more than one array. Resolve the native step by its registered label.
                candidates = [arr[index] for arr in raw.values() if isinstance(arr, list) and index < len(arr) and isinstance(arr[index],dict)]
                matched = [row for row in candidates if (str(row.get("step")) + " / " + str(row.get("expected")) == sample["assertion"]
                           or row.get("test") == sample["assertion"] or row.get("name") == sample["assertion"])]
                if len(matched) != 1:
                    raise ValueError((ref["path"], index, sample["assertion"]))
                content = matched[0]
            rows.append(dict(row=index + 1, body_sha256=digest(rfc8785.dumps(content))))
        assert rows
        sources.append(dict(path=ref["path"], file_sha256=ref["sha256"], rows=rows))
    if "dedicated_case" in case:
        detail = case["dedicated_case"]
        native_source(detail["path"], detail["sha256"])
        sources.append(dict(path=detail["path"], file_sha256=detail["sha256"]))
    return sources


def run(index, output):
    cases = json.loads(index.read_bytes())["rows"]
    originals = {r["id"]: source_observations(r) for r in cases}
    initial = snapshot("matrix")
    revised = snapshot("matrix-concise")
    assert initial.keys() == revised.keys()
    token = secrets.token_urlsafe(32)
    reader_hash = digest(token.encode())
    expiry = int(time()) + 3600
    with TemporaryDirectory(prefix="eaief-scoped-case-observation-") as home:
        dbfile = Path(home) / "claims.sqlite"
        client = ClaimTraceReader(SQLiteTraceStore(dbfile, token))
        guest = ClaimTraceReader(SQLiteTraceStore(dbfile, secrets.token_urlsafe(32)))
        observed = []
        with closing(sqlite3.connect(dbfile)) as db:
            db.executescript((ROOT / "src/eaief/audit/claim_archive.sql").read_text(encoding="utf-8"))
            db.execute("CREATE UNIQUE INDEX unique_reader ON origin_grant(tenant,kind,id,revision,token_sha256)")
            def put(kind, key, provider, body):
                body_bytes = rfc8785.dumps(body)
                reference = dict(tenant=TENANT, kind=kind, id=key, revision=1, producer=provider, sha256=digest(body_bytes))
                db.execute("INSERT OR IGNORE INTO origin VALUES(?,?,?,?,?,?)", (TENANT, kind, key, 1, provider, body_bytes))
                db.execute("INSERT OR IGNORE INTO origin_grant VALUES(?,?,?,?,?,?)", (TENANT, kind, key, 1, reader_hash, expiry))
                return reference
            with db:
                for cell in sorted(revised):
                    task, arm, seed = cell
                    model_key = "/".join((task, arm, str(seed)))
                    tool_origin = put("tool", model_key, "two-local-model-receivers",
                                      {"initial":initial[cell], "revised":revised[cell], "meaning":"advisory delivery only"})
                    for suffix in ("P","N","R"):
                        case_id = task.replace("T-AC-", "T-AC") + "-" + suffix
                        path = model_key + "/" + suffix
                        refs = [put("source", case_id, "observed-case-readback", originals[case_id]),
                                put("policy", case_id, "synthetic-observation-reader", {"tenant":TENANT, "task":task,
                                    "visibility":"identified SIM test-observation only", "criterion":case_id,
                                    "allowed":"read indexed checks", "draft_changes_business_state":False}),
                                tool_origin]
                        claim = dict(tenant=TENANT, task=task, id=path, evidence=refs)
                        db.execute("INSERT INTO claim VALUES(?,?,?,?)", (TENANT,task,path,rfc8785.dumps(claim)))
                        db.execute("INSERT INTO claim_grant VALUES(?,?,?,?,?)", (TENANT,task,path,reader_hash,expiry))
            for task, arm, seed in sorted(revised):
                for suffix in ("P","N","R"):
                    key = "/".join((task,arm,str(seed),suffix))
                    result = client.read(task,key)
                    assert result["state"] == "verified" and len(result["origins"]) == 3
                    assert guest.read(task,key) == {"state":"unknown"}
                    observed.append(dict(task=task,variant=arm,seed=seed,case=task.replace("T-AC-", "T-AC")+"-"+suffix,
                                         readback=result,ungranted_read="unknown"))
            with db:
                db.execute("UPDATE origin_grant SET expires=0 WHERE kind='tool'")
            assert all(client.read(r["task"],r["readback"]["id"]) == {"state":"unknown"} for r in observed)
    assert len(observed)==18*42*3 and set(originals)=={r["case"] for r in observed}
    output.mkdir(parents=True,exist_ok=False)
    with (output/"observations.jsonl.gz").open("xb") as dest, gzip.GzipFile(fileobj=dest,mode="wb",mtime=0) as compressed:
        for row in observed:
            compressed.write(rfc8785.dumps(row)+b"\n")
    report = dict(task_cells=len(revised), case_receipts=len(observed), original_cases=len(originals),
                  grant_observed=len(observed), ungranted_unknown=len(observed), expired_tool_unknown=len(observed),
                  source_index=str(index.relative_to(ROOT)), source_index_sha256=digest(index.read_bytes()),
                  scope="Independent technical origin resolution for every SIM case entry across two model drafts. Existing native business checks are read, not rerun, for each key.",
                  raw_sha256=digest((output/"observations.jsonl.gz").read_bytes()))
    (output/"manifest.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(report)


if __name__=="__main__":
    run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
