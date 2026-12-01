"""Replay equivalent genuine domain commands over HTTP, CLI and the browser and compare independent source records."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/ui")]
from adapters.agent.reference.demo import demo
from adapters.agent.reference.http import serve
from eaief.ui import Workspace
from eaief.ui.__main__ import http
from eaief.ui.view_1 import TaskView


def pin(path):return sha256(path.read_bytes()).hexdigest()
def write(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+"\n","utf8")


def seal(inputs,out,key,checks,components):
    dispatch=ROOT/"evidence/admission/project-development/dispatch"
    cur=json.loads((dispatch/"current.json").read_bytes())
    registry=json.loads((dispatch/cur["registry"]["path"]).read_bytes())["records"]
    ready=json.loads((dispatch/cur["dispatch"]["path"]).read_bytes())["ready_product_cards"]
    node="W11-"+key
    if node not in ready and registry.get(node,{}).get("status")!="ACCEPTED":raise ValueError("Product card is unavailable")
    card=next(n for n in json.loads((inputs/"plan/dispatch/dag.json").read_bytes())["nodes"] if n["id"]==node)
    write(out/"checks.json",checks)
    source=["src/eaief/ui/"+x for x in ("__init__.py","workspace.html","__main__.py")]+components
    manifest=dict(node_id=node,producer_id="Codex /root/platform",issued_at=datetime.now(timezone.utc).isoformat(),
        checks=len(checks),components={x:pin(ROOT/x) for x in source},inputs={x:pin(inputs/x) for x in card["detail"]["inputs"]},
        upstream={x:registry[x]["subject_sha256"] for x in card["deps"]},raw={x.name:pin(x) for x in out.iterdir() if x.is_file()},
        scope="Locally authorized isolated native services, equivalent HTTP/CLI/Chrome commands, independent source observations.")
    write(out/"manifest.json",manifest)
    print(node,len(checks),pin(out/"manifest.json"))


def run(inputs,pg,browser_python,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def ck(k,a,b):
        checks.append(dict(case=k,actual=a,expected=b,passed=a==b))
        if a!=b:raise AssertionError(checks[-1])
    def commands(key):
        return [(o,dict(p)) for o,p in [("create_task",dict(prompt="Original "+key,scope="SIM domain")),("clarify_task",dict(question="Which month?")),
            ("resume_task",dict(answer="November")),("propose_requirements",dict(proposal="October and November")),("cancel_task",{})]]
    with TemporaryDirectory(prefix="eaief-u01-",ignore_cleanup_errors=True) as temp:
        home=Path(temp)
        with demo(inputs,pg,home/"native") as env:
            ledger=env["env"]["budget"]
            view=TaskView(ledger,"site_east");space=Workspace({"U01":view})
            roles={"requester-one":"requester","another":"requester","reader":"analyst","no-view":"requester"}
            tokens={actor:secrets.token_urlsafe(30) for actor in roles}
            for actor,role in roles.items():env["enroll"](actor,tokens[actor],1,{"views":[] if actor=="no-view" else ["U01"]},role=role)
            with serve(env["host"],workspace=space) as server:
                port=server["port"];token=tokens["requester-one"];key="U01"
                def api(q="",body=None,t=token):
                    status,raw,fmt=http(port,t,"/api/views/U01"+q,body)
                    return status,raw.decode("utf-8-sig") if fmt.startswith("text/csv") else json.loads(raw)
                def body(k,op,p,rev):return dict(record_id=k,operation=op,revision=rev,parameters=p)
                def cli(req):
                    reqfile=home/"request.json";write(reqfile,req)
                    res=subprocess.run([sys.executable,"-I","-B",str(ROOT/"src/eaief/ui/__main__.py"),"action","--port",str(port),"--view",key,"--request",str(reqfile)],
                         env=dict(os.environ,EAIEF_WORKSPACE_SESSION=token),check=True,capture_output=True)
                    return json.loads(res.stdout)["body"]["result"]
                ck("blank private list",api()[1]["state"],"empty")
                for lane in ("api","cli"):
                    for rev,(op,params) in enumerate(commands(lane)):
                        b=body(lane,op,params,rev)
                        got=api(body=b)[1]["result"] if lane=="api" else cli(b)
                        ck(lane+" "+op,got["revision"],rev+1)
                ck("optimistic stale",api(body=body("api","cancel_task",{},1))[0],409)
                ck("no foreign task export","Original" in api("?format=csv",t=tokens["another"])[1],False)
                ck("no view mapping",api(t=tokens["no-view"])[0],403)
                ck("analyst cannot mutate",api(body=body("new","create_task",commands("new")[0][1],0),t=tokens["reader"])[0],403)
                ck("trusted gate cannot be caller supplied",api(body=body("injected","create_task",dict(prompt="x",scope="y",gate="ready"),0))[0],400)
                ck("immutable original prompt",api(body=body("api","propose_requirements",dict(prompt="other",proposal="x"),5))[0],400)
                first=api("?limit=1")[1];ck("authorized paging",api("?limit=1&cursor="+first["next_cursor"])[1]["items"][0]["id"],"cli")
                before=api("?events_after=0")[1]["next_sequence"]
                cases=[dict(id="browser",op=op,params=p,state="partial" if op=="clarify_task" else "ready") for op,p in commands("browser")]
                config=dict(view=key,base=f"http://127.0.0.1:{port}",ticket=space.ticket(token),denied=space.ticket(tokens["no-view"]),out=str(out),
                            initial="ready",final="ready",invalid="error",steps=cases)
                browser=subprocess.run([browser_python,"-I","-B",str(ROOT/"tests/ui/workspace_lanes_browser.py")],input=json.dumps(config).encode(),capture_output=True,timeout=130)
                if browser.returncode:raise RuntimeError(browser.stderr.decode(errors="replace")[-3000:])
                checks.extend(json.loads(browser.stdout))
                events=api("?events_after="+str(before))[1];ck("reconnect after cursor",[e["id"] for e in events["items"]],["browser"]*5)
                ck("foreign events invisible",api("?events_after=0",t=tokens["another"])[1]["items"],[])
                with closing(sqlite3.connect(ledger.path.as_uri()+"?mode=ro",uri=True)) as witness:
                    rows=list(witness.execute("SELECT w.record,w.prompt,s.prompt_ref,s.state,s.revision,w.answer,w.proposal FROM workspace_tasks w JOIN steps s ON s.id=w.id ORDER BY w.record"))
                    history=list(witness.execute("SELECT w.record,e.revision,e.state,e.detail FROM events e JOIN workspace_tasks w ON w.id=e.step ORDER BY w.record,e.revision"))
                for lane,p,h,s,rev,ans,proposal in rows:
                    ck(lane+" independent immutable original",[p,h],["Original "+lane,"sha256:"+sha256(("Original "+lane).encode()).hexdigest()])
                    ck(lane+" independent latest",[s,rev,ans,proposal],["cancelled",5,"November","October and November"])
                    ck(lane+" native ordered transitions",[e[3] for e in history if e[0]==lane],[o for o,_ in commands(lane)])
                ck("exact native tasks",len(rows),3);write(out/"native-observations.json",dict(rows=rows,history=history))
                write(out/"wire.json",server["trace"])
    seal(inputs,out,"U01",checks,["src/eaief/ui/view_1/__init__.py","tests/ui/task_workspace.py","tests/ui/workspace_lanes_browser.py"])


if __name__=="__main__":run(*(Path(p).resolve() for p in sys.argv[1:]))
