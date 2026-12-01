"""Local, immutable execution receipts for source-authorized selected-period analysis."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

import rfc8785
from eaief.catalog._temporal import row_digest
from eaief.context._package import build as build_context, pin as context_pin


def default_store():
    user_data = os.environ.get("LOCALAPPDATA")
    return (Path(user_data) if user_data else Path.home()/".local/share")/"EAIEF"/"selected-period-evidence.sqlite"


def digest(value):
    return sha256(rfc8785.dumps(value)).hexdigest()


def catalog_origin(catalog, entity, expected):
    """Read only the attested, currently permitted body matching this exact witness."""
    with catalog._authorized(entity) as (db,_):
        rows = catalog._rows(db,entity)
        matches = [r for r in rows if r[2]==expected and r[5] and r[6]]
        if len(matches)!=1 or row_digest(matches[0][3])!=expected:
            raise PermissionError("Registered origin is unavailable")
        return dict(body=matches[0][3], locator=matches[0][4],
                    snapshot=catalog._snapshot(entity,rows), versions=[list(r[:3]) for r in rows])


def context_origins(service,context,docs):
    grant,authority = service._authority(context["task_id"])
    if context["compression"]["strategy"]!="full":
        raise ValueError("Selected-period evidence requires a full context")
    origins = {d["source_ref"]["id"]:catalog_origin(service.catalog,d["source_ref"]["id"],d["source_sha256"])
               for d in docs}
    items = [{key:d[key] for key in ("tenant","scope","kind","unit","root","text","approved",
                                       "valid_from","valid_until","known","source_sha256")} for d in docs]
    snapshot = dict(epoch=grant["epoch"],items=items)
    binding = dict(allow=True,destination=grant["destination"],epoch=grant["epoch"],tenant=authority["tenant"],
                   scope=grant["scope"],as_of=grant["as_of"],known_at=grant["known_at"],
                   subject=authority["subject"],required=grant["required"])
    native = dict(strategy="full",compact=build_context(snapshot,binding,grant["question"],"full"),authority=authority,
                  refs=[{k:d[k] for k in ("source_ref","evidence_ref","source_snapshot")} for d in docs],ranked=[])
    grant_entity = "@context/"+authority["subject"]+"/"+context["task_id"]
    return dict(semantic=native,snapshot=snapshot,origins=origins,
                grant=catalog_origin(service.catalog,grant_entity,authority["grant_sha256"]))


def capture(planner, context_ref, opened, parameters, grant, source, columns, sql, query, metric_authority):
    packet = planner.contexts.reopen(context_ref)
    context = packet["context"]
    gate = planner.contexts.gate
    task, stage = context["task_id"], context["stage"]
    with closing(sqlite3.connect(gate.authority, uri=True)) as db:
        tenant, actor, revision, native = gate._source(db, task, stage)
    gate_result = gate.evaluate(task,stage)
    gate_ref = context["gate_ref"]
    if (tenant != context["tenant"] or actor != context["subject_ref"] or revision != gate_ref["revision"]
            or sha256(native.encode()).hexdigest() != gate_ref["id"] or gate_result["source_sha256"] != gate_ref["id"]):
        raise ValueError("Context gate changed before archival")
    proposal = dict(context_ref=context_ref, parameters=parameters, context_pin=packet["semantic_sha256"],
                    body={key:opened[key] for key in ("kind","plan","order","capabilities")})
    if digest([opened["reference"],digest(proposal)]) != opened["digest"]:
        raise ValueError("Execution plan differs from its native content digest")
    physical = {key:{"columns":columns[key],"rows":len(rows),
                     "sha256":sha256(json.dumps(rows,separators=(",",":"),allow_nan=False).encode()).hexdigest()}
                for key,rows in source.items()}
    catalogs = getattr(metric_authority,"catalogs",None)
    metric_origins = {w["sha256"]:catalog_origin(catalogs[w["source"]],w["entity"],w["sha256"])
                      for w in grant["witnesses"]} if catalogs is not None else {}
    return {"schema":2,"execution":uuid4().hex, "tenant":tenant, "actor":actor, "plan_ref":opened["reference"],
            "plan_digest":opened["digest"], "proposal":proposal, "context":context, "documents":packet["documents"],
            "context_origins":context_origins(planner.contexts,context,packet["documents"]),
            "metric_origins":metric_origins,"metric_origin_mode":"native" if catalogs is not None else "external-witness",
            "gate":{"source":native,"decision":gate_result}, "metric":grant, "physical_sources":physical,
            "sql":sql.decode("utf8"), "query":query}


def validate(record):
    proposal = record["proposal"]
    docs = record["documents"]
    context = record["context"]
    if (digest([record["plan_ref"],digest(proposal)]) != record["plan_digest"]
            or proposal["context_pin"] != context["compression"]["semantic_sha256"]
            or proposal["context_ref"]["revision"] != context["revision"]
            or [d["source_ref"] for d in docs] != context["information_refs"]
            or [d["evidence_ref"] for d in docs] != context["evidence_refs"]
            or any("sha256:"+digest(json.loads(d["text"])) != d["root"]
                   or d["evidence_ref"]["id"] != d["source_sha256"] for d in docs)
            or any(c["evidence_ref"] not in context["evidence_refs"] for c in proposal["body"]["capabilities"].values())
            or sha256(record["sql"].encode()).hexdigest() != record["query"]["sql_sha256"]
            or sha256(record["gate"]["source"].encode()).hexdigest() != context["gate_ref"]["id"]
            or record["gate"]["decision"]["source_sha256"] != context["gate_ref"]["id"]
            or record["gate"]["decision"]["decision"] != "Ready"
            or {a["id"] for a in proposal["body"]["plan"]["asset_refs"]} != set(record["physical_sources"])):
        raise ValueError("Incomplete or inconsistent execution evidence")
    if record.get("schema",1)==1:
        return
    origins=record["context_origins"]
    native=origins["semantic"]
    if (record["schema"]!=2 or context_pin(native)!=proposal["context_pin"]
            or context_pin(origins["snapshot"])!=native["compact"]["snapshot"]
            or row_digest(origins["grant"]["body"])!=native["authority"]["grant_sha256"]
            or native["authority"]["gate_sha256"]!=context["gate_ref"]["id"]):
        raise ValueError("Context authority preimage mismatch")
    for d in docs:
        origin=origins["origins"][d["source_ref"]["id"]]
        if row_digest(origin["body"])!=d["source_sha256"] or origin["snapshot"]["sha256"]!=d["source_snapshot"]:
            raise ValueError("Source row or context snapshot mismatch")
    if record["metric_origin_mode"]=="native" and set(record["metric_origins"])!=set(record["metric"]["roots"]):
        raise ValueError("Metric witness set mismatch")
    for pin,origin in record["metric_origins"].items():
        if row_digest(origin["body"])!=pin:
            raise ValueError("Metric witness bytes changed")
    for origin in [origins["grant"],*origins["origins"].values(),*record["metric_origins"].values()]:
        snap=origin["snapshot"].copy()
        expected=snap.pop("sha256")
        if row_digest(dict(snap,versions=origin["versions"]))!=expected:
            raise ValueError("Source revision vector mismatch")


def archive(database, record):
    validate(record)
    database = Path(database)
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Pre-create with owner-only POSIX access. Windows inherits its operator-owned directory ACL.
    descriptor = os.open(database, os.O_CREAT | os.O_RDWR, 0o600)
    os.close(descriptor)
    raw = rfc8785.dumps(record)
    pin = sha256(raw).hexdigest()
    with closing(sqlite3.connect(database, timeout=10)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS executions (sha256 TEXT PRIMARY KEY, body BLOB NOT NULL)")
        db.execute("INSERT OR IGNORE INTO executions VALUES (?,?)",(pin,raw))
        if db.execute("SELECT body FROM executions WHERE sha256=?",(pin,)).fetchone() != (raw,):
            raise ValueError("Execution evidence archive conflict")
    return {"sha256":pin, "plan_sha256":record["plan_digest"], "context_sha256":digest(record["context"])}


def reopen(database, pin):
    with closing(sqlite3.connect(Path(database).resolve().as_uri()+"?mode=ro", uri=True)) as db:
        row = db.execute("SELECT body FROM executions WHERE sha256=?",(pin,)).fetchone()
    if not row or sha256(row[0]).hexdigest() != pin:
        raise ValueError("Execution evidence unavailable or changed")
    record = json.loads(row[0])
    validate(record)
    return record
