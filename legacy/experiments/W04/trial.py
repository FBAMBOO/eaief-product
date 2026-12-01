"""Run isolated W04 candidate oracles; each node gets a separate subject and raw evidence."""
import argparse
from contextlib import closing
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
from threading import Thread
from urllib.parse import urlsplit, parse_qs
import zipfile

from ingestion import FileFeed, SQLFeed, LoopbackFeed, Projection
from relations import RelationIndex

ROOT = Path(__file__).resolve().parents[2]
PLAN_PIN = "2c784f7d3814875267f227a9b45be800ba929217cd01a7ad1a55a1605d09d6c0"


def sha(b):
    return hashlib.sha256(b).hexdigest()


class Recorder:
    def __init__(self):
        self.rows = []

    def check(self, name, expected, actual):
        self.rows.append({"case":name, "expected":expected, "actual":actual, "pass":actual==expected})

    def rejection(self, name, exc, operation):
        try:
            operation()
        except exc as err:
            self.check(name, exc.__name__, type(err).__name__)
        else:
            self.check(name, exc.__name__, "accepted")


def ingest_trial(tmp, r):
    events = [
        (1,"a","x",1,"upsert","10"), (2,"b","private",1,"upsert","private"),
        (3,"a","y",1,"upsert","20"), (4,"a","x",2,"delete",None),
        (5,"a","z",1,"upsert","30"), (6,"a","x",1,"upsert","10")]
    keys = ("cursor","tenant","id","version","kind","value")
    path = tmp / "source.json"
    database = tmp / "source.db"
    exposed = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            route = urlsplit(self.path)
            q = parse_qs(route.query)
            if (route.path != "/changes" or self.headers.get("Authorization") != "Bearer test-a"
                    or q.get("tenant") != ["a"]):
                self.send_error(403)
                return
            after = int(q["after"][0])
            selected = [row for row in exposed if row["tenant"] == "a" and row["cursor"] > after]
            body = json.dumps(selected).encode()
            self.send_response(200)
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def publish(n):
        exposed[:] = [dict(zip(keys,x)) for x in events[:n]]
        path.write_text(json.dumps(exposed),encoding="utf8")
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS changes(cursor INTEGER PRIMARY KEY, tenant,id,version INTEGER,kind,value)")
            db.execute("DELETE FROM changes")
            db.executemany("INSERT INTO changes VALUES(?,?,?,?,?,?)",events[:n])

    server = ThreadingHTTPServer(("127.0.0.1",0),Handler)
    thread=Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:
        outputs=[]
        for name, feed in (("file",FileFeed(path)),("sql",SQLFeed(database)),
                           ("api",LoopbackFeed(server.server_port,"test-a"))):
            publish(3)
            target=tmp/(name+".projection")
            proj=Projection(target)
            key=("test-source","a","fixture-reader",1)
            proj.allow(*key,True)
            try:
                summary=proj.ingest(key,feed)
                r.check(name+"_initial",{"x":"10","y":"20"},proj.snapshot(key))
                r.check(name+"_initial_vector",{"test-source":3},summary["snapshot_vector"])
                r.rejection(name+"_tenant",PermissionError,lambda:proj.ingest((key[0],"b",key[2],1),feed))
                publish(6)
                def interrupt():
                    raise ConnectionError("synthetic interruption before projection and cursor commit")
                r.rejection(name+"_interrupted",ConnectionError,lambda:proj.ingest(key,feed,before_commit=interrupt))
                r.check(name+"_rolled_back",{"x":"10","y":"20"},proj.snapshot(key))
                proj.db.close()
                proj=Projection(target)
                final=proj.ingest(key,feed)
                r.check(name+"_delta",[(4,"delete"),(5,"upsert"),(6,"upsert")],
                        [(e["cursor"],e["kind"]) for e in final["events"]])
                r.check(name+"_source_oracle",{"y":"20","z":"30"},proj.snapshot(key))
                r.check(name+"_no_replay",[],proj.ingest(key,feed)["events"])
                r.check(name+"_stale_replay",{"test-source":6},proj.ingest(key,feed,full=True)["snapshot_vector"])
                r.check(name+"_full_equivalence",{"y":"20","z":"30"},proj.snapshot(key))
                r.check(name+"_unobservable","unknown_deletions",proj.ingest(key,feed,observable=False)["health"])
                proj.allow(*key[:3],2,False)
                r.rejection(name+"_withdrawn",PermissionError,lambda:proj.snapshot(key))
                proj.allow(*key[:3],3,True)
                fresh=(*key[:3],3)
                r.check(name+"_new_grant_empty",{},proj.snapshot(fresh))
                proj.ingest(fresh,feed)
                r.check(name+"_reconcile",{"y":"20","z":"30"},proj.snapshot(fresh))
                outputs.append(final)
            finally:
                proj.db.close()
        r.check("three_adapter_contracts",outputs[:1]*2,outputs[1:])
        variants=[(7,"a","z",1,"upsert","changed"),(8,"a","y",1,"delete",None),(9,"a","y",1,"upsert","20"),
                  (10,"a","x",None,"upsert","unknown"),(11,"a","x",1,"upsert","10"),(12,"a","x",3,"upsert","30")]
        events.extend(variants)
        for name, feed in (("file",FileFeed(path)),("sql",SQLFeed(database)),("api",LoopbackFeed(server.server_port,"test-a"))):
            publish(12)
            proj=Projection(tmp/(name+".projection"))
            try:
                key=("test-source","a","fixture-reader",3)
                proj.ingest(key,feed)
                r.check(name+"_equal_conflict_tombstone_unknown",{},proj.snapshot(key))
                proj.ingest(key,feed,full=True)
                r.check(name+"_barriers_on_full_replay",{},proj.snapshot(key))
                events.append((13,"a","x",4,"reconcile","40"))
                publish(13)
                proj.ingest(key,feed)
                r.check(name+"_explicit_reconciliation",{"x":"40"},proj.snapshot(key))
                proj.ingest(key,feed,full=True)
                r.check(name+"_idempotent_reconciliation",{"x":"40"},proj.snapshot(key))
                events.pop()
            finally:
                proj.db.close()
        from urllib.error import HTTPError
        r.rejection("http_source_rechecks_delegation",HTTPError,lambda:LoopbackFeed(server.server_port,"wrong").read("a",0))
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def relation_trial(tmp, r):
    for profile in ("none","partial","mature"):
        def ontology(tenant, source):
            if profile=="none" or tenant!="a":
                raise AssertionError("unexpected ontology access")
            return "ee" if source=="origin" or profile=="mature" and source=="mirror" else None
        idx=RelationIndex("a",profile,ontology)
        row=dict(tenant="a",allowed=True,verified=True,name="usage",unit="USD",grain="account",root="r1",
                 revision=1,source_id="origin",entity="ee",value=30)
        check=lambda name,expected,actual:r.check(profile+"_"+name,expected,actual)
        check("local","recorded",idx.accept(row))
        check("mirror","recorded",idx.accept(dict(row,source_id="mirror")))
        check("foreign_denied","denied",idx.accept(dict(row,source_id="foreign",tenant="b")))
        for field,value in (("unit","minutes"),("grain","day")):
            idx.accept(dict(row,source_id=field,root=field,**{field:value}))
        v=idx.resolve("use1","usage","USD","account")
        check("distinct_root",["r1"],v["roots"])
        check("scoped_identity",["candidate",30,False],[v["status"],v["value"],v["published"]])
        check("reverse",["use1"],sorted(idx.reverse["mirror"]))
        check("authorized_probe_count",0 if profile=="none" else 2,len(idx.probes))
        idx.accept(dict(row,source_id="conflict",entity="another",root="r2",value=31))
        check("new_evidence_invalidates",False,"use1" in idx.projections)
        v=idx.resolve("use2","usage","USD","account")
        check("homonym_conflict",["conflict",False],[v["status"],v["published"]])
        check("withdraw","withdrawn",idx.accept(dict(row,source_id="conflict",revision=3,withdrawn=True)))
        check("late_ignored","late_or_duplicate",idx.accept(dict(row,source_id="conflict",revision=2,value=32)))
        check("rollback",["use1","use2"],[t["use"] for t in idx.history])
        v=idx.resolve("use3","usage","USD","account")
        check("recompute",["candidate",["r1"],False],[v["status"],v["roots"],v["published"]])
        check("no_cross_profile_access",True,all(p["tenant"]=="a" for p in idx.probes))
        idx.accept(dict(row,source_id="origin",revision=1,withdrawn=True))
        idx.accept(dict(row,source_id="origin",revision=1))
        check("equal_revision_tombstone_sticky",True,idx.facts["origin"]["withdrawn"])
        idx.accept(dict(row,source_id="origin",revision=None))
        idx.accept(dict(row,source_id="origin",revision=2))
        check("unknown_revision_sticky",True,idx.facts["origin"]["uncertain"])
        idx.accept(dict(row,source_id="origin",revision=3,reconciled=True))
        check("source_reconciliation",False,idx.facts["origin"].get("withdrawn",False))


def main(node, plan, out):
    raw=plan.read_bytes()
    if sha(raw)!=PLAN_PIN:
        raise ValueError("plan digest mismatch")
    with zipfile.ZipFile(plan) as z:
        dag=json.loads(z.read("EAIEF_development programme/dispatch/dag.json"))["nodes"]
    card=next(n for n in dag if n["id"]==node)
    run={"X-SCOPE-W04-T02":ingest_trial,"X-SCOPE-W04-T03":relation_trial}.get(node)
    if run is None:
        raise ValueError("unsupported trial: "+node)
    out.mkdir(parents=True,exist_ok=False)
    def write(name,data):
        (out/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
    write("criteria.json",dict(reference=card["reference"],plan_sha256=PLAN_PIN,**card["detail"]))
    r=Recorder()
    with tempfile.TemporaryDirectory(prefix="eaief-w04-") as d:
        run(Path(d),r)
    (out/"observations.jsonl").write_text("".join(json.dumps(row,ensure_ascii=False)+"\n" for row in r.rows),encoding="utf8")
    components=[Path(__file__).resolve(), Path(__file__).with_name("ingestion.py" if node.endswith("T02") else "relations.py")]
    subject=dict(node=node,scope=card["detail"]["operation"],files={p.relative_to(ROOT).as_posix():sha(p.read_bytes()) for p in components},
                 execution="F0_SYNTHETIC_ONLY",formal_acceptance=False,qualification=False)
    write("subject.json",subject)
    failures=[row["case"] for row in r.rows if not row["pass"]]
    write("manifest.json",dict(node=node,executor="Codex /root/baselines",checks=len(r.rows),failures=failures,
          artifact_sha256={name:sha((out/name).read_bytes()) for name in ("criteria.json","observations.jsonl","subject.json")},
          alternative="Compare complete rescan of the authorized source with incremental projections and explicit conflict handling.",
          rollback="Discard the isolated projection and replay original source or retain an explicit unknown.",
          resources="Python standard library on one Windows host; no third-party service or enterprise data.",
          disposition="REWORK" if failures else "PRODUCER_OBSERVED_PENDING_INDEPENDENT_REVIEW"))
    print(node,len(r.rows),failures)
    return bool(failures)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("node")
    parser.add_argument("plan",type=Path)
    parser.add_argument("out",type=Path)
    a=parser.parse_args()
    raise SystemExit(main(a.node,a.plan,a.out))
