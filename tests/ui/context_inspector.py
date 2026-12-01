"""Exercise the nine-view technical build using HTTP, the protected-session CLI and Chromium."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]
LAUNCH=ROOT/"integrations/20261130/context-inspector/workspace.py"


def check(output,system_python):
    api=runpy.run_path(str(LAUNCH))
    output.mkdir(exist_ok=False,parents=True)
    assertions=[]
    def expect(key,actual,want):
        ok=actual==want
        assertions.append(dict(check=key,actual=actual,expected=want,passed=ok))
        (output/"checks.json").write_text(json.dumps(assertions,ensure_ascii=False,indent=2),"utf8")
        if not ok:raise AssertionError(key)
    with TemporaryDirectory(prefix="eaief-inspector-qa-",ignore_cleanup_errors=True) as home:
        base=Path(home)
        with api["running"](base,api["defaults"]()) as (state,source,space,scopes):
            from eaief.ui.__main__ import http
            from adapters.agent.reference.session_store import encode
            urls="/api/views/U04"
            def call(actor,url=urls,body=None):
                code,b,_=http(state["port"],state["actors"][actor],url,body)
                return code,json.loads(b)
            def open_rows(actor):
                code,data=call(actor)
                if code!=200 or len(data["items"])!=1:raise AssertionError(data)
                return data["items"][0]
            actor="context-requester"; port=state["port"]
            record=open_rows(actor)
            aud=open_rows("context-auditor")
            expect("all product views registered",sorted(space.views),["U0"+str(i) for i in range(1,10)])
            expect("both explicitly authorized presentations agree",aud["summary"],record["summary"])
            expect("unassigned role cannot list inspector",call("task-analyst")[0],403)
            expect("native current context revision",record["summary"]["reference"]["revision"],2)
            expect("current obligations and hard citations",len(record["summary"]["hard_atoms"]),4)
            expect("source metadata added at next generation",record["summary"]["changes"],dict(previous=1,current=2,added=1,removed=0,replaced=0))
            expect("input is receiver-observed",record["summary"]["metrics"]["input_tokens"]["observation"],"actual")
            expect("inference is unobserved",record["summary"]["metrics"]["generated_tokens"],{"observation":"unobservable"})
            # Physically inspect both immutable database revisions in an independent read-only connection.
            database,=base.glob("resource-context/*/contexts.sqlite")
            with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
                rows=[json.loads(x[0]) for x in db.execute("SELECT package FROM contexts ORDER BY revision")]
            expect("current M05 budget",record["summary"]["budget"],rows[-1]["budget"])
            expect("pinned references equal native M05",record["summary"]["hard_atoms"] and [r["source"] for r in record["summary"]["hard_atoms"]],
                   [i["ref"] for i in rows[-1]["selection_log"] if i["decision"]=="pinned"])
            expect("old native revision is refused",call(actor,urls,dict(operation="inspect",record_id=record["id"],revision=record["revision"]+8,parameters={}))[0],409)
            with closing(sqlite3.connect(source)) as db,db:
                db.execute("UPDATE inspector_access SET enabled=0 WHERE actor='context-auditor'")
            expect("withdrawn audience has empty listing",call("context-auditor")[1]["items"],[])
            expect("withdrawn audience cannot open earlier record",call("context-auditor",urls,dict(operation="inspect",record_id=aud["id"],revision=aud["revision"],parameters={}))[0],409)
            with closing(sqlite3.connect(source)) as db,db:
                db.execute("UPDATE inspector_access SET enabled=1,revision=2 WHERE actor='context-auditor'")
            expect("current permission version invalidates a prior actor cursor",open_rows("context-auditor")["revision"]!=aud["revision"],True)
            session=base/"qa.session"
            session.write_bytes(encode(state))
            cli=subprocess.run([sys.executable,"-I","-B","-X","utf8",str(LAUNCH),"query","--session-file",str(session),"--actor",actor,
                                "--view","U04"],capture_output=True,check=True,timeout=90)
            expect("CLI matches live HTTP projection",json.loads(cli.stdout)["body"]["items"][0],record)
            status,ticket=call(actor,"/api/workspace-ticket",{})
            expect("single-use workspace session",status,200)
            proc=subprocess.run([str(system_python),"-I","-B","-X","utf8",str(ROOT/"tests/ui/context_inspector_browser.py")],
                input=json.dumps(dict(port=port,ticket=ticket["ticket"],source=str(source),csv=str(output/"browser.csv"))).encode(),
                capture_output=True,timeout=240)
            if proc.returncode:raise RuntimeError(proc.stderr.decode("utf8",errors="replace")[-2300:])
            browser=json.loads(proc.stdout)
            expect("browser request returns the same safe projection",browser["summary"],record["summary"])
            expect("all six required client states",set(browser["states"])>=set(["loading","empty","denied","stale","error","partial"]),True)
            for key in ("prompt","documents","canonical_utf8","signature_hex","observed","credential_ref","private_cot"):
                expect("private field omitted "+key,('"'+key+'"') in json.dumps(record["summary"]),False)
            (output/"browser.json").write_bytes(json.dumps(browser,ensure_ascii=False,indent=2).encode())
            (output/"native-current.json").write_bytes(json.dumps(dict(task=rows[-1]["task_id"],budget=rows[-1]["budget"],
                 revisions=[r["revision"] for r in rows],selection=rows[-1]["selection_log"]),ensure_ascii=False,indent=2).encode())
    sources=[LAUNCH,Path(__file__),ROOT/"tests/ui/context_inspector_browser.py",ROOT/"src/eaief/ui/view_4/__init__.py"]
    manifest=dict(card="W11-U04",mode="synthetic-engineering",timestamp=datetime.now(timezone.utc).isoformat(),
                  checks=len(assertions),all_passed=all(r["passed"] for r in assertions),scope="Nine loopback views; read-only U04 over a registered CAP-04 M05 source",
                  components={f.relative_to(ROOT).as_posix():sha256(f.read_bytes()).hexdigest() for f in sources},
                  evidence={f.name:sha256(f.read_bytes()).hexdigest() for f in sorted(output.iterdir()) if f.is_file()})
    (output/"manifest.json").write_bytes(json.dumps(manifest,ensure_ascii=False,indent=2).encode())
    print(manifest["checks"],manifest["all_passed"])


if __name__=="__main__":
    check(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
