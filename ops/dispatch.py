"""Track local work alongside the frozen EAIEF scheduler. Local events never grant authority."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import zipfile


ROOT = Path(__file__).resolve().parents[1]
PLAN_SHA = "2c784f7d3814875267f227a9b45be800ba929217cd01a7ad1a55a1605d09d6c0"
EVENT_STATES = {"DISPATCHED", "REWORK", "OBSERVED", "TECHNICAL_ACCEPT", "PREPARED", "AWAIT_EXTERNAL"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def internal_dispatch(scope, nodes, order, dag, owner_data):
    folder = ROOT / "evidence/admission/project-development/dispatch"
    path = folder / "current.json"
    if not path.exists():
        return {}, None
    current = json.loads(path.read_bytes())
    ref = current["registry"]
    record_path = (folder / ref["path"]).resolve()
    if not record_path.is_relative_to(folder.resolve()):
        raise ValueError("Internal registry outside project evidence")
    raw = record_path.read_bytes()
    if sha(raw) != ref["sha256"]:
        raise ValueError("Internal registry digest mismatch")
    record = json.loads(raw)
    if (record["binding"] != current["binding"] or record["dag_sha256"] != dag
            or not owner_data or current["binding"]["target_version"] != "sha256:" + owner_data["packet_sha256"]):
        raise ValueError("Internal development case binding mismatch")
    states = scope["evaluate"](nodes, order, record["records"], current["binding"], folder, datetime.now(timezone.utc))
    invalid = [key for key, status in states.items() if status["status"] == "INVALID_EVIDENCE"]
    if invalid:
        raise ValueError("Invalid internal development evidence: " + ", ".join(invalid))
    for key, receipt in record["records"].items():
        refs = receipt.get("evidence", {})
        locations = {}
        for label, proof in refs.items():
            target = (folder / proof["path"]).resolve()
            if not target.is_relative_to(folder.resolve()):
                raise ValueError("Development receipt outside project archive: " + key)
            if receipt["status"] in {"REWORK", "INCONCLUSIVE"} and sha(target.read_bytes()) != proof["sha256"]:
                raise ValueError("Changed evidence for stopped work: " + key)
            locations[label] = target.relative_to(ROOT).as_posix()
        states[key].update(project_subject=receipt.get("subject_sha256", ""), project_evidence=locations,
                           project_reviewer=receipt.get("reviewer_id", ""))
    filed = {}
    for name, pin in record.get("added_batches", {}).items():
        if not name.startswith("owner-inputs/"):
            continue
        if name != "owner-inputs/" + pin + ".json":
            raise ValueError("Owner return path does not match its registration")
        raw = (folder / name).read_bytes()
        if sha(raw) != pin:
            raise ValueError("Changed owner return " + name)
        response, source, _ = map(json.loads, json.loads(raw)["documents"])
        if source["binding"] != current["binding"] or response["binding"] != current["binding"]:
            raise ValueError("Incorrect case on owner return " + name)
        received = scope["timestamp"](source["received_at"])
        for row in response["decisions"]:
            key = row["node_id"]
            if key not in filed or received > filed[key][0]:
                filed[key] = (received, row["decision"], name)
    return states, dict(registry=ref, binding=current["binding"],
        owner_returns={k:dict(decision=v[1], source=v[2]) for k,v in sorted(filed.items())},
        counts=dict(Counter(v["status"] for v in states.values())),
        ready=[n for n in order if states[n]["status"] == "READY"
               or states[n]["status"] == "REWORK" and not states[n]["missing"]])


def verify_refs(events):
    checked={}
    def check(name,expected):
        path=(ROOT/name).resolve()
        if not path.is_relative_to(ROOT):
            raise ValueError("Evidence outside repository: "+name)
        if name not in checked:
            checked[name]=sha(path.read_bytes())
        if checked[name]!=expected:
            raise ValueError("Changed local evidence: "+name)
        return path
    for event in events:
        for name,expected in event["evidence"].items():
            path=check(name,expected)
            if name.endswith(".evidence-index.json"):
                index=json.loads(path.read_bytes())
                if index["schema"]!="eaief-local-evidence-v1" or index["node"]!=event["node"]:
                    raise ValueError("Evidence index binding differs")
                for member,pin in index["files"].items():
                    check(member,pin)


def journal_rows(db):
    return [dict(at=at,**json.loads(data)) for at,data in db.execute("select at,payload from events order by id")]


def read_response_intakes(root, dag_sha256, node_ids, *, packet_sha256=None):
    """Read local observations only. The frozen scheduler never consumes these records."""
    root = root.resolve()
    inbox = root / "evidence/admission/returns"
    receipts = []
    latest = {}
    timestamps = {}
    observations = {}
    tied = set()
    allowed = set(node_ids)
    folders = sorted(inbox.iterdir()) if inbox.exists() else []
    for folder in folders:
        if not folder.is_dir():
            continue
        pin = folder.name
        path = folder / "receipt.json"
        if not path.exists() and (len(pin) != 64 or any(c not in "0123456789abcdef" for c in pin)):
            continue
        source = folder / "response.json"
        if not all(p.resolve().is_relative_to(root) for p in (path, source)):
            raise ValueError("Response intake outside repository")
        raw = source.read_bytes()
        original = json.loads(raw.decode("utf-8-sig"))
        receipt_bytes = path.read_bytes()
        receipt = json.loads(receipt_bytes.decode("utf-8-sig"))
        if (sha(raw) != pin or receipt.get("response_sha256") != pin
                or receipt.get("schema") != "eaief-local-response-intake-v1"
                or original.get("schema") != "eaief-human-responses-v1"
                or original.get("dag_sha256") != dag_sha256
                or receipt.get("dag_sha256", dag_sha256) != dag_sha256
                or receipt.get("authority_verified", False) is not False
                or receipt.get("formal_promotions", 0) != 0):
            raise ValueError("Response intake binding mismatch: " + pin)
        packet = original.get("packet_sha256", "")
        if (not isinstance(packet, str) or len(packet) != 64 or any(c not in "0123456789abcdef" for c in packet)
                or receipt.get("packet_sha256", packet) != packet):
            raise ValueError("Response packet binding mismatch: " + pin)
        if packet_sha256 is not None and packet != packet_sha256:
            continue
        evidence = receipt.get("evidence_sha256", {})
        if not isinstance(evidence, dict):
            raise ValueError("Invalid response evidence index: " + pin)
        for name, digest in evidence.items():
            member = Path(name)
            checked = (folder / member).resolve()
            if member.anchor or not checked.is_relative_to(folder.resolve()) or not checked.is_file():
                raise ValueError("Invalid response evidence path: " + name)
            with checked.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    raise ValueError("Changed response evidence: " + name)
        exported = original["exported_at"]
        stamp = datetime.fromisoformat(exported.replace("Z", "+00:00"))
        if stamp.utcoffset() is None or receipt.get("exported_at") != exported:
            raise ValueError("Response intake time mismatch: " + pin)
        answers = original["answers"]
        items = receipt["items"]
        if not isinstance(answers, list) or not isinstance(items, list) or not answers:
            raise ValueError("Missing response intake items: " + pin)
        originals = {a["item_id"]: a for a in answers}
        ids = [i["item_id"] for i in items]
        if (not all(isinstance(k, str) and k.strip() for k in ids)
                or len(originals) != len(answers) or len(set(ids)) != len(ids) or set(ids) != set(originals)):
            raise ValueError("Response intake item IDs differ: " + pin)
        relative = path.relative_to(root).as_posix()
        receipts.append(dict(response_sha256=pin, receipt=relative, receipt_sha256=sha(receipt_bytes),
                             packet_sha256=packet, exported_at=exported, items=len(ids)))
        for item in items:
            key = item["item_id"]
            nodes = item["nodes"]
            disposition = item["disposition"]
            original_answer = originals[key]
            if (any(item[k] != original_answer.get(k) for k in ("decision", "subject_sha256") if k in item)
                    or ("submitted_subject_sha256" in item and
                        item["submitted_subject_sha256"] != original_answer.get("fields", {}).get("subject_sha256"))
                    or item.get("authority_verified", False) is not False
                    or item.get("grants_formal_access", False) is not False):
                raise ValueError("Response observation differs from its source or claims authority: " + key)
            if (not isinstance(disposition, str) or not disposition.strip() or not isinstance(nodes, list)
                    or not all(isinstance(n, str) and n in allowed for n in nodes) or len(nodes) != len(set(nodes))):
                raise ValueError("Invalid response disposition or DAG mapping: " + key)
            if key in timestamps and stamp < timestamps[key]:
                continue
            # Identical-time exports may overlap. Never silently select between conflicting observations.
            signature = (originals[key], item, packet)
            if key in timestamps and stamp == timestamps[key]:
                if signature != observations[key]:
                    tied.add(key)
                continue
            tied.discard(key)
            latest[key] = dict(item, exported_at=exported, response_sha256=pin, packet_sha256=packet, receipt=relative)
            timestamps[key] = stamp
            observations[key] = signature
    if tied:
        raise ValueError("Conflicting response intakes at the latest timestamp: " + ", ".join(sorted(tied)))
    mapped = {node for item in latest.values() for node in item["nodes"]}
    return latest, dict(receipt_count=len(receipts), item_count=len(latest), mapped_nodes=len(mapped),
                        disposition_counts=dict(Counter(i["disposition"] for i in latest.values())),
                        unmapped_items=sorted(i for i, entry in latest.items() if not entry["nodes"]),
                        formal_promotions=0, receipts=receipts)


def load_release(plan, archive):
    data = plan.read_bytes()
    if sha(data) != PLAN_SHA:
        raise ValueError("Plan archive digest mismatch")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        def get(name):
            return z.read("EAIEF_development plan/" + name)
        code = get("tools/dispatch.py")
        dag = get("dispatch/dag.json")
        cards = {r["id"]:r for r in json.loads(get("tasks/session_cards.json"))["tasks"]}
        edges = list(csv.DictReader(io.StringIO(get("trace/links.tsv").decode("utf-8-sig")), delimiter="\t"))
    # Load the publisher's exact dispatcher from the verified plan, with its CLI entry disabled.
    scope = {"__file__":str(ROOT/"ops/vendor/dispatch.py"), "__name__":"eaief_frozen_dispatch"}
    exec(compile(code, "frozen_plan/tools/dispatch.py", "exec"),scope)
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/"dag.json"
        path.write_bytes(dag)
        nodes, order, pin = scope["load_graph"](path,archive)
    return scope,nodes,order,pin,cards,edges


def record(db, node, state, message, evidence):
    if state not in EVENT_STATES or not message.strip():
        raise ValueError("Invalid local event")
    files = {}
    for arg in evidence:
        p = (ROOT/arg).resolve()
        if not p.is_relative_to(ROOT) or not p.is_file():
            raise ValueError("Evidence must be an existing file in the product repository")
        files[p.relative_to(ROOT).as_posix()] = sha(p.read_bytes())
    if state != "DISPATCHED" and not files:
        raise ValueError("A technical event needs evidence")
    event = dict(node=node,state=state,message=message,evidence=files)
    payload = json.dumps(event,sort_keys=True,ensure_ascii=False)
    db.execute("insert or ignore into events(at,node,state,payload) values(?,?,?,?)",
               (datetime.now(timezone.utc).isoformat(),node,state,payload))


def main(a):
    scope,nodes,order,dag,cards,edges = load_release(a.plan,a.archive)
    binding_fields = scope["BIND"] + scope["SITE"]
    records,binding,folder = scope["load_ledger"](a.ledger,a.pin,dag,nodes,[getattr(a,k) for k in binding_fields])
    def schedule():
        return scope["evaluate"](nodes,order,records,binding,folder,datetime.now(timezone.utc))
    dest=ROOT/"evidence/dispatch"
    dest.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(dest/"journal.sqlite", timeout=30)
    try:
        db.executescript("create table if not exists events(id integer primary key,at,node,state,payload unique);"
                         "create table if not exists recalculations(id integer primary key,at,event_count,formal_counts,basis);")
        with db:
            db.execute("begin immediate")
            for event in a.events:
                if event["node"] not in nodes:
                    raise ValueError(event["node"])
                record(db,event["node"],event["state"],event["message"],event["evidence"])
                current=schedule()
                counts=scope["Counter"](r["status"] for r in current.values())
                db.execute("insert into recalculations(at,event_count,formal_counts,basis) "
                           "select ?,count(*),?,? from events",(datetime.now(timezone.utc).isoformat(),
                           json.dumps(counts,sort_keys=True),a.pin or "ARCHIVE_CUTOFF"))
            state=schedule()
            rows=journal_rows(db)
            latest={r["node"]:r for r in rows}
            verify_refs(rows)
            responses,intake_summary=read_response_intakes(ROOT,dag,nodes)
            owner_file = ROOT / "evidence/admission/project-development/owner-decisions.json"
            owner_decisions = {}
            approved_scope = None
            if owner_file.exists():
                sys.path.insert(0, str(ROOT / "ops"))
                from owner_decisions import validate_owner_decisions
                approved_scope = validate_owner_decisions(owner_file, ROOT)
                owner_decisions = {r["node_id"]: r["decision"] for r in approved_scope["decisions"]}
            project_states, project_summary = internal_dispatch(scope,nodes,order,dag,approved_scope)
            if project_summary:
                owner_decisions.update({k:v["decision"] for k,v in project_summary["owner_returns"].items()})
            response_nodes={}
            for key in sorted(responses):
                for node in responses[key]["nodes"]:
                    response_nodes.setdefault(node,[]).append(responses[key])
            ids={k:[] for k in nodes}
            for edge in edges:
                for side,other in (("from","to"),("to","from")):
                    kind,_,key=edge[side].partition(":")
                    if kind=="task" and key in ids:
                        ids[key].append(edge[other])
            # Readers see complete projections via atomic replacement. The journal remains authoritative for local events.
            paths=[]
            def write(name, body):
                path=dest/name
                staging=path.with_suffix(path.suffix+".tmp")
                staging.write_text(body,encoding="utf8")
                paths.append((staging,path))
            table=io.StringIO()
            writer=csv.writer(table, delimiter="\t",lineterminator="\n")
            writer.writerow(["node","work_package","kind","formal_at_basis","waiting_on","local_work","evidence",
                             "dependencies","trace","scope","title","formal_reason","blocking_roots",
                             "response_items","response_disposition","response_receipt","project_development_decision",
                             "project_development_status","project_waiting_on","project_reason","project_subject_sha256",
                             "project_raw_evidence","project_independent_review","project_reviewer","project_authority"])
            frontier={}
            for k in order:
                n=nodes[k]
                event=latest.get(k,{})
                observed=response_nodes.get(k,[])
                project = project_states.get(k, {})
                proof = project.get("project_evidence", {})
                if state[k]["status"]=="ACCEPTED":
                    frontier[k]=set()
                elif state[k]["status"]=="BLOCKED":
                    frontier[k]=set().union(*(frontier[p] for p in state[k]["missing"]))
                else:
                    frontier[k]={k}
                writer.writerow([k,n.get("wp"),n["kind"],state[k]["status"],",".join(state[k]["missing"]),
                    event.get("state","")," ".join(event.get("evidence",{})),",".join(n["deps"]),",".join(sorted(set(ids[k]))),
                    n.get("scope_id") or cards.get(k,{}).get("scope_requirements",{}).get("exact_operation",""),n["title"],
                    state[k]["reason"],",".join(sorted(frontier[k])),",".join(x["item_id"] for x in observed),
                    ",".join(x["disposition"] for x in observed),",".join(x["receipt"] for x in observed),owner_decisions.get(k,""),
                    project.get("status",""),",".join(project.get("missing",[])),project.get("reason",""),
                    project.get("project_subject",""),proof.get("raw",""),proof.get("review",""),
                    project.get("project_reviewer",""),proof.get("authority","")])
            write("tasks.tsv",table.getvalue())
            write("events.jsonl","".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows))
            invalid=[k for k in order if state[k]["status"]=="INVALID_EVIDENCE"]
            snapshot=dict(basis="ORGANIZATION_EXPORT" if a.ledger else "ARCHIVE_CUTOFF",binding=binding,
                          organization_export_pin=a.pin,dag_sha256=dag,nodes=len(nodes),cards=len(cards),
                          edges=sum(len(n["deps"]) for n in nodes.values()),events=len(rows),invalid=invalid,
                          formal_counts=dict(scope["Counter"](s["status"] for s in state.values())),response_intake=intake_summary,
                          ready=[k for k in order if state[k]["status"]=="READY"],local_latest={k:r["state"] for k,r in latest.items()})
            if owner_decisions:
                snapshot["project_development"] = dict(decisions=owner_decisions,
                    source=owner_file.relative_to(ROOT).as_posix(), source_sha256=sha(owner_file.read_bytes()), dispatch=project_summary)
            write("snapshot.json",json.dumps(snapshot,indent=2,ensure_ascii=False))
            for staging,path in paths:
                staging.replace(path)
        print(json.dumps(snapshot["formal_counts"],sort_keys=True))
        if project_summary:
            print("Internal product development " + json.dumps(project_summary["counts"], sort_keys=True))
        return 2 if invalid else 0
    finally:
        db.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan",type=Path,default=ROOT.parent/"EAIEF_product-development-specification_F2-E3_G1-r1_zh.zip")
    parser.add_argument("--archive",type=Path,default=ROOT.parent/"EAIEF_F2_E3_zh.zip")
    parser.add_argument("--ledger",type=Path)
    parser.add_argument("--pin")
    for field in ("case-id","target-id","target-version","deployment-mode","site","region"):
        parser.add_argument("--"+field)
    parser.add_argument("--record-file",type=Path,help="JSON list of local work events to append")
    parser.add_argument("--verify",action="store_true",help="Integrity verification runs on every refresh")
    parser.add_argument("--historical",action="store_true",help="Read the predecessor's original governance scope")
    parser.add_argument("--queue",action="store_true",help="List current reference work and scoped decisions")
    parser.add_argument("--node",help="Inspect one current reference DAG node")
    args=parser.parse_args()
    sys.path.insert(0, str(ROOT / "ops"))
    from reference_dispatch import active, run as reference_run
    if active() and not args.historical and not args.ledger:
        if args.pin or any(getattr(args,k) for k in ("case_id","target_id","target_version","deployment_mode","site","region")):
            parser.error("Reference runs use the active isolated binding; select the historical ledger for a site query.")
        reference_run(refresh=not args.verify, node=args.node, queue=args.queue, record=args.record_file)
        sys.exit(0)
    if args.historical and args.record_file:
        parser.error("Historical baseline is read-only")
    args.events=json.loads(args.record_file.read_bytes()) if args.record_file else []
    sys.exit(main(args))
