"""Exercise registered Context Inspector roles via its packaged CLI, API and loopback browser."""
from contextlib import closing
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlencode


def write(path,obj):
    with path.open("x",encoding="utf8") as f: json.dump(obj,f,ensure_ascii=False,indent=2)


def browser():
    from playwright.sync_api import sync_playwright, expect
    settings=json.load(sys.stdin)
    outcomes={}
    with sync_playwright() as tool:
        client=tool.chromium.launch(channel="chrome",args=["--disable-background-networking"])
        try:
            for role,ticket in settings["tickets"].items():
                context=client.new_context()
                page=context.new_page()
                page.goto(f"http://127.0.0.1:{settings['port']}/workspace/U04#ticket="+ticket)
                state=page.locator("#view-state")
                if role=="task-analyst":
                    expect(state).to_have_attribute("data-state","denied",timeout=45000)
                    assert not page.locator("#list button").count() and not page.locator("#views a[href='/workspace/U04']").count()
                    outcomes[role]=dict(state="denied",items=[],visible_operations=page.locator("#operation option").all_text_contents())
                    assert not outcomes[role]["visible_operations"]
                    context.close()
                    continue
                expect(page.locator("button[data-id='capacity-morning']")).to_be_visible(timeout=45000)
                ids=page.locator("#list button").evaluate_all("(rows) => rows.map(r=>r.dataset.id)")
                pages=[ids]
                if role=="context-requester":
                    page.locator("#next").press("Enter")
                    expect(page.locator("#list button")).to_have_count(1,timeout=45000)
                    pages.append(page.locator("#list button").evaluate_all("(rows) => rows.map(r=>r.dataset.id)"))
                page.locator("#search").fill("capacity-morning")
                page.locator("#search").press("Enter")
                expect(page.locator("button[data-id='capacity-morning']")).to_be_visible(timeout=45000)
                page.locator("button[data-id='capacity-morning']").press("Enter")
                actions={}
                for name in ("inspect","version_diff"):
                    page.select_option("#operation",name)
                    page.locator("#apply").press("Enter")
                    expect(page.locator("#action-result")).to_contain_text("summary",timeout=45000)
                    actions[name]=json.loads(page.locator("#action-result").inner_text())
                with page.expect_download() as event:
                    page.locator("#export").press("Enter")
                target=Path(settings["out"])/(role+".csv")
                event.value.save_as(target)
                outcomes[role]=dict(pages=pages,actions=actions,csv_sha256=sha256(target.read_bytes()).hexdigest())
                context.close()
        finally:
            client.close()
    print(json.dumps(outcomes))


def exercise(app,out,validator):
    launch=app/"integrations/20261130/context-inspector/workspace.py"
    api=runpy.run_path(str(launch))
    with TemporaryDirectory(prefix="u04chs-",ignore_cleanup_errors=True) as scratch:
        work=Path(scratch)
        with api["running"](work,api["defaults"]()) as (live,source,space,scopes):
            from adapters.agent.reference.session_store import encode
            from eaief.ui.__main__ import http
            session=work/"protected.session";session.write_bytes(encode(live))
            roles=["context-requester","context-auditor","task-analyst"]
            def get(role,route,body=None):
                code,raw,ct=http(live["port"],live["actors"][role],route,body)
                return (code,raw) if ct.startswith("text/csv") else (code,json.loads(raw))
            def cli(role,*,parameters=None,action=None):
                call="action" if action else "query"
                switches=[]
                if action:
                    request=work/"action.json";request.write_text(json.dumps(action),"utf8");switches=["--request",request]
                else:
                    for k,v in (parameters or {}).items():switches.extend(["--"+k,str(v)])
                p=subprocess.run([sys.executable,"-I","-B","-X","utf8",launch,call,"--session-file",session,"--actor",role,"--view","U04",*switches],
                                 capture_output=True,check=True,timeout=90)
                if parameters and parameters.get("format")=="csv" and p.stdout.startswith(b"\xef\xbb\xbf"): return 200,p.stdout
                value=json.loads(p.stdout);return value["status"],value["body"]
            owner="resource-requester";example="capacity-morning";url="/api/views/U04"
            # Thirty additional synthetic resource-owner tasks are granted only to the requester, without a prepared context.
            with closing(sqlite3.connect(source)) as db,db:
                raw,=db.execute("SELECT body FROM current_sources WHERE task=?",(example,)).fetchone()
                grant=db.execute("SELECT tenant,actor,role,enabled,revision,expires FROM inspector_access WHERE actor=?",(roles[0],)).fetchone()
                for i in range(1,31):
                    task=f"extra-{i:02d}"
                    create=dict(operation="create_task",record_id=task,revision=0,
                                parameters=dict(prompt="Inspect the scoped synthetic resource.",scope="CAP-04/sha256:"+sha256(raw).hexdigest()))
                    assert get(owner,"/api/views/U01",create)[0]==200
                    db.execute("INSERT INTO current_sources VALUES(?,?,?,1,?)",(grant[0],owner,task,raw))
                    db.execute("INSERT INTO inspector_access VALUES(?,?,?,?,?,?,?)",(*grant[:3],task,*grant[3:]))
            reads={}
            def both(role,parameters=None,action=None):
                endpoint=url+("?"+urlencode(parameters) if parameters else "")
                observed=get(role,endpoint,action)
                assert observed==cli(role,parameters=parameters,action=action)
                return observed
            tickets={role:get(role,"/api/workspace-ticket",{})[1]["ticket"] for role in roles}
            p=subprocess.run([validator,"-I","-B","-X","utf8",__file__,"browser"],
                input=json.dumps(dict(tickets=tickets,port=live["port"],out=str(out))).encode(),capture_output=True,timeout=360)
            if p.returncode: raise RuntimeError(p.stderr.decode(errors="replace")[-1300:])
            rendered=json.loads(p.stdout)
            write(out/"browser-parity.json",rendered)
            for role in roles:
                code,first=both(role,dict(limit=30))
                if role==roles[2]:
                    assert code==403 and first=={"state":"denied"} and rendered[role]["state"]=="denied"
                    assert both(role,{"format":"csv"})==(403,{"state":"denied"})
                    reads[role]=dict(status=code,list=first,csv_status=403)
                    continue
                assert code==200
                pages=[[row["id"] for row in first["items"]]]
                if first["next_cursor"]:
                    second=both(role,dict(limit=30,cursor=first["next_cursor"]))[1]
                    assert second["next_cursor"] is None
                    pages.append([row["id"] for row in second["items"]])
                assert pages==rendered[role]["pages"]
                desired=[example]+([f"extra-{n:02d}" for n in range(1,31)] if role==roles[0] else [])
                assert [key for page in pages for key in page]==desired
                code,summary=both(role,dict(q=example))
                row,=summary["items"]
                csv_body=both(role,dict(q=example,format="csv"))[1]
                assert csv_body==(out/(role+".csv")).read_bytes()
                exported=list(csv.DictReader(io.StringIO(csv_body.decode("utf-8-sig"))))
                assert len(exported)==1 and exported[0]["id"]==row["id"]
                outcomes={}
                for op in ("inspect","version_diff","set_status"):
                    cmd=dict(operation=op,record_id=example,revision=row["revision"],parameters={})
                    code,value=both(role,action=cmd)
                    if op=="set_status":
                        assert code==400 and value=={"state":"error"}
                    else:
                        assert code==200 and value["result"]==rendered[role]["actions"][op]
                    outcomes[op]=dict(status=code,payload=value)
                stale=dict(operation="inspect",record_id=example,revision=row["revision"]+800,parameters={})
                assert both(role,action=stale)==(409,{"state":"stale"})
                reads[role]=dict(pages=pages,record=row,actions=outcomes,stale_status=409,csv_digest=sha256(csv_body).hexdigest())
            with closing(sqlite3.connect(source)) as db,db:
                db.execute("UPDATE current_sources SET enabled=0 WHERE task=?",(example,))
            for role in roles[:2]:
                assert both(role,{"format":"csv"})==(403,{"state":"denied"})
                reads[role]["source_withdrawn_csv_status"]=403
            write(out/"api-cli-parity.json",reads)
            chain,_=next(iter(space.views["U05"].service.sessions.values()))
            rows=[]
            for ver in ("v1","v2"):
                part=chain[ver]
                receipt=part["receipt"]["observed"]
                rows.append(dict(context=part["context"],reference=part["reference"],body=receipt["body"],
                                 receipt=receipt["sha256"],native_receipt=part["receipt"]["body_sha256"]))
            write(out/"native-receivers.json",rows)


if __name__=="__main__":
    if sys.argv[1]=="browser": browser()
    else: exercise(*(Path(v).resolve() for v in sys.argv[1:]))
