"""Exercise deterministic references via JSON file, SQLite and loopback JSON adapters."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Thread
from urllib.request import ProxyHandler, build_opener

sys.path.insert(0,str(Path(__file__).resolve().parent))
from catalog import resolve, row_digest


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    mappings={"file":{"qty":"orders"},"sql":{"count":"orders"},"api":{"qty":"orders","visits":"visitors"}}
    aliases={"absent":{},"partial":{"sql":{"count":"orders"}},"rich":mappings}
    baseline=[]
    for source, field in (("file","qty"),("sql","count"),("api","qty")):
        base=dict(tenant="T",source=source,field=field,id=71,version=1,known=5,valid_from=0,valid_until=20,active=True,value=138)
        second=base|dict(version=2,known=8,value=176)
        baseline.extend([base,second,second|dict(version=3,known=15,active=False),
                         base|dict(tenant="U",value=999999),base|dict(id=72,active=None),
                         base|dict(id=73,value=40),base|dict(id=73,value=41),
                         base|dict(id=74,valid_from=21),base|dict(id=75,known=12)])
        if source=="api":baseline.append(base|dict(field="visits",value=1760))
    # The fixture authority freezes the synthetic approved input before transport.
    # Compute witnesses from its declarations; the three readers cannot self-attest.
    approved = {row_digest(r) for r in baseline if r.get("active") is True}
    def source(s):
        return [r for r in baseline if r["source"]==s]
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        (root/"file.json").write_text(json.dumps(source("file")),encoding="utf8")
        with closing(sqlite3.connect(root/"source.db")) as db:
            db.execute("create table input(body text not null)")
            db.executemany("insert into input values(?)",[(json.dumps(r),) for r in source("sql")]);db.commit()
        response=json.dumps(source("api")).encode()
        class API(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_GET(self):
                if self.path!="/records":
                    self.send_error(404);return
                self.send_response(200);self.send_header("Content-Length",str(len(response)));self.end_headers()
                self.wfile.write(response)
        with HTTPServer(("127.0.0.1",0), API) as srv:
            worker=Thread(target=srv.serve_forever,daemon=True);worker.start()
            try:
                with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{srv.server_port}/records",timeout=4) as r:
                    api_rows=json.load(r)
            finally:
                srv.shutdown();worker.join()
        with closing(sqlite3.connect((root/"source.db").as_uri()+"?mode=ro",uri=True)) as db:
            sql_rows=[json.loads(s) for s, in db.execute("select body from input")]
        data=json.loads((root/"file.json").read_bytes())+sql_rows+api_rows
    results=[]
    for s in mappings:
        for profile,m in aliases.items():
            query=dict(tenant="T",source=s,id=71,metric="orders",as_of=10,known_at=9)
            for label,params,status,value in [
                ("known_v1",dict(known_at=6),"fact",138),("known_v2",{},"fact",176),
                ("withdrawn",dict(known_at=16),"unavailable",None),("early",dict(known_at=4),"unavailable",None),
                ("outside_validity",dict(as_of=22),"unavailable",None),("absent_tombstone",dict(id=72),"degraded",None),
                ("conflicting_duplicate",dict(id=73),"conflict",None),("reversed_time",dict(id=74),"degraded",None),
                ("late",dict(id=75),"unavailable",None),("unregistered",dict(source="unknown"),"degraded",None),
                ("unrelated_tenant",dict(tenant="X"),"unavailable",None),("distinct_metric",dict(metric="visitors"),
                          "fact" if s=="api" else "unavailable",1760 if s=="api" else None)]:
                req=query|params
                snapshot_rows=data if label=="withdrawn" else [r for r in data if r["active"] is not False]
                ans=resolve(snapshot_rows,mappings,m,req,verified_rows=approved)
                ok=ans["status"]==status and ans.get("value")==value
                if status=="fact":
                    ok=ok and ans["dependency"]==[req["tenant"],s,req["id"],ans["version"],ans["field"]] and ans["known"]<=req["known_at"]
                results.append(dict(source=s,profile=profile,case=label,current_snapshot=("after source tombstone" if label=="withdrawn" else "before source tombstone"),request=req,expected=[status,value],result=ans,passed=ok))
    (out/"fixture-authority.json").write_text(json.dumps(sorted(approved),indent=2),encoding="utf8")
    (out/"source-rows.json").write_text(json.dumps(data,indent=2),encoding="utf8")
    (out/"assertions.jsonl").write_text("".join(json.dumps(r)+"\n" for r in results),encoding="utf8")
    assert all(r["passed"] for r in results)
    print(f"{len(results)} decisions; all row and lineage comparisons passed")

if __name__=="__main__": run(Path(sys.argv[1]))
