"""Reopen both selected revisions and observe an authorized U08 disclosure and withdrawal on the running nine-view build."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]
BASE=ROOT/"integrations/20261130/context-inspector"
def pin(path):return sha256(path.read_bytes()).hexdigest()


def run(out,mode):
    launch=runpy.run_path(str(BASE/"workspace.py"))
    reviewed=mode=="reviewed"
    revisions=json.loads((BASE/"development-components.json").read_bytes())
    with TemporaryDirectory(prefix="eaief-check-revisions-",ignore_cleanup_errors=True) as tmp:
        with launch["running"](Path(tmp),launch["defaults"](),reviewed=reviewed) as (session,_,workspace,_):
            from eaief.ui.__main__ import http
            from eaief.knowledge.invalidation import KnowledgeConsumers
            loaded={}
            for file,row in revisions["replacements"].items():
                loc=Path(sys.modules[row["module"]].__file__).resolve()
                assert loc==(BASE/row["reviewed_file"] if reviewed else ROOT/file).resolve()
                actual=pin(loc)
                assert actual==row["reviewed_sha256" if reviewed else "development_sha256"]
                loaded[row["module"]]=dict(path=loc.relative_to(ROOT).as_posix(),sha256=actual)
            if not reviewed:
                wallet=Path(sys.modules["eaief.gates.profiles.wallet"].__file__).resolve()
                assert pin(wallet)==revisions["added"][wallet.relative_to(ROOT).as_posix()]
                loaded["wallet"]=dict(path=wallet.relative_to(ROOT).as_posix(),sha256=pin(wallet))
            assert hasattr(KnowledgeConsumers,"read_for_task") != reviewed
            assert len(workspace.views)==9
            def api(role,path="U08",body=None):
                c,b,_=http(session["port"],session["actors"][role],"/api/views"+("/"+path if path else ""),body)
                if c!=200:raise AssertionError((role,path,c,b[-150:]))
                return json.loads(b)
            transitions=[]
            def action(role,verb,before,after):
                row,=[r for r in api(role)["items"] if r["state"]==before]
                data=dict(reason="Registered synthetic component revision verification")
                if verb in ("verify","accept"):data["proof_ref"]=row["proof_ref"]
                response=api(role,body=dict(record_id=row["id"],revision=row["revision"],operation=verb,parameters=data))["result"]
                assert response["state"]==after
                transitions.append((role,verb,after,response["revision"]))
                return response
            a=action("author","submit","pending","candidate")
            action("verifier","verify","candidate","verified")
            action("business_approver","accept","verified","accepted")
            action("publisher","publish","accepted","active")
            visible=api("reader")["items"]
            assert visible and visible[0]["id"]==a["id"]
            results={}
            if not reviewed:
                view=workspace.views["U08"];key=a["knowledge_id"];rev=a["content_revision"];scope=("local-domain","SIM","research")
                def authenticated(role):
                    principal=api(role,"")["principal"]
                    return KnowledgeConsumers(view.resolve_session(principal),view.consumers)
                reader=authenticated("reader");security=authenticated("security")
                body_hash=reader.cache("index",key,rev,scope)
                task="case-review-watch"
                assert sha256(reader.read_for_task("index",task,key,rev,scope)).hexdigest()==body_hash
                before=reader.recheck_task(task)
                disclosure=security.disclosures("index",key,rev,scope)
                assert before["status"]=="current" and disclosure["receipts"][0]["body_sha256"]==body_hash
            action("security","revoke","active","revoked")
            assert api("reader")["items"]==[]
            if not reviewed:
                receipts=security.invalidate(key,rev)
                after=reader.recheck_task(task)
                assert all(x["status"]=="cleared" for x in receipts.values()) and after["status"]=="blocked"
                assert security.disclosures("index",key,rev,scope)==disclosure
                with closing(sqlite3.connect(Path(view.consumers["index"]).resolve().as_uri()+"?mode=ro",uri=True)) as source:
                    original=source.execute("SELECT principal,body_sha256 FROM disclosures WHERE tenant=? AND knowledge_id=? AND revision=?",("site_east",key,rev)).fetchall()
                    assert original==[("reader",body_hash)]
                results=dict(before=before,after=after,disclosure=disclosure,original_recipient_rows=original,cleared=sorted(receipts))
    out.mkdir(exist_ok=False,parents=True)
    result=dict(mode=mode,loaded=loaded,registered_views=9,transitions=transitions,technical_readback=results,
                provenance_manifest=pin(BASE/"development-components.json"),workspace=pin(BASE/"workspace.py"),formal_acceptance=None)
    (out/"observations.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),"utf8")
    print(mode,len(transitions),len(loaded))

if __name__=="__main__":run(Path(sys.argv[1]),sys.argv[2])
