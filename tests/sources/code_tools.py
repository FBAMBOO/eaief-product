"""Reconcile quoted Git data and scoped tool receipts through authenticated product entry points."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler,HTTPServer
from importlib import import_module
import json
import gc
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(Path(__file__).resolve().parent)]
from scoped_fixture import scoped_fixture
from adapters.source.scoped import Unavailable
from tool_observer import observe


def git_data(folder):
    repo=folder/"repo"
    repo.mkdir()
    def git(*args):
        return subprocess.run(["git","-C",str(repo),"-c","user.name=Fixture","-c","user.email=fixture@local.invalid",
                "-c","commit.gpgsign=false",*args],check=True,capture_output=True,text=True).stdout.strip()
    git("init","-q","-b","work")
    p=repo/"artifact.txt"
    p.write_bytes(b"one line\nTEST_SECRET\nthird line\n")
    git("add",p.name);git("commit","-qm","first")
    commit=git("rev-parse","HEAD")
    item=dict(branch="work",path=p.name,commit=commit,classification="public_fixture",lines=[1,1])
    rules=dict(objects={"artifact":dict(branch="work",file=p.name,commit=commit,revision=1,first=1,last=2,
                                        classification="public_fixture",git_head="repo/.git/HEAD")})
    def trials(get,check,denied):
        check("independent native blob quotation",get()["quotation"],git("show",commit+":"+p.name).splitlines()[0])
        p.write_text("new\n",encoding="utf8");git("add",p.name);git("commit","-qm","second")
        denied("moved branch head",get)
        git("update-ref","refs/heads/work",commit)
        check("original branch restored",get()["commit"],commit)
    return {"artifact":item},rules,trials


def tools_data(folder):
    dbfile=folder/"receiver.sqlite"
    with closing(sqlite3.connect(dbfile)) as db,db:
        db.execute("CREATE TABLE dataset(tenant,key,value)")
        db.execute("CREATE TABLE observations(tenant,principal,object_key,revision INTEGER,transport,tool,receipt,protocol,audience,outcome)")
        for mode in ("API","MCP","CLI"):
            db.execute("INSERT INTO dataset VALUES(?,?,?)",("site_east","tool-"+mode,"read-"+mode))
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path!="/read":
                self.send_error(404);return
            value=observe(dbfile,"API").encode()
            self.send_response(200);self.end_headers();self.wfile.write(value)
        def log_message(self,*_):pass
    helper=str(Path(__file__).with_name("tool_observer.py"))
    entries={}
    for mode in ("API","MCP","CLI"):
        entries["tool-"+mode]=dict(transport=mode,tool="read",receipt="r-"+mode,protocol="fixture-tool/v1",
                                   schema="read-only/v1",audience="fixture-port",credential_mode="delegated_reference")
    rules=dict(tools={k:dict(v,revision=1,receiver=dbfile.name) for k,v in entries.items()})
    def trials(get,check,denied):
        check("self assertion alone gives unknown",get()["effect"],"unknown")
        with HTTPServer(("127.0.0.1",0),Handler) as server:
            thread=Thread(target=server.handle_request);thread.start()
            with closing(HTTPConnection("127.0.0.1",server.server_port,timeout=3)) as conn:
                conn.request("GET","/read");reply=conn.getresponse()
                check("independent API response",[reply.status,reply.read().decode()],[200,"read-API"])
            thread.join()
        mcp={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"read","arguments":{}}}
        result=subprocess.run([sys.executable,"-I","-B",helper,str(dbfile),"MCP"],input=json.dumps(mcp),
                              text=True,check=True,capture_output=True)
        check("independent MCP response",json.loads(result.stdout)["result"]["content"][0]["text"],"read-MCP")
        result=subprocess.run([sys.executable,"-I","-B",helper,str(dbfile),"CLI","read"],text=True,check=True,capture_output=True)
        check("independent CLI response",result.stdout.strip(),"read-CLI")
        for key in entries:
            check("receiver reconciliation "+key,get(key)["effect"],"verified")
        with closing(sqlite3.connect(dbfile)) as db,db:db.execute("UPDATE observations SET principal='unrelated' WHERE transport='API'")
        check("wrong recipient principal",get()["effect"],"unknown")
        with closing(sqlite3.connect(dbfile)) as db,db:db.execute("UPDATE observations SET principal='analyst' WHERE transport='API'")
    return entries,rules,trials


def run(card,inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(name,actual,expected):
        checks.append(dict(case=name,expected=expected,actual=actual,passed=actual==expected))
        if actual!=expected:raise AssertionError(checks[-1])
    def denied(name,fn):
        try:fn()
        except (Unavailable,PermissionError):check(name,"unavailable","unavailable")
        else:raise AssertionError(name)
    with TemporaryDirectory() as temp:
        folder=Path(temp)
        entries,rules,trials=(git_data if card=="S09" else tools_data)(folder)
        first=next(iter(entries))
        with scoped_fixture(inputs,pg,folder,card,policy=rules) as (catalog,ledger,grant,_,_):
            port=import_module("adapters.source.class_"+str(int(card[1:]))).open_source(catalog,folder)
            def append(key,rev,data,op="put",acl=("analyst",),tenant="site_east"):
                ledger.event(tenant,key,rev,data,op=op,acl=acl)
            for key,v in entries.items():append(key,1,v)
            append("foreign",1,entries[first],tenant="site_west")
            append("concealed",1,entries[first],acl=("outside",))
            get=lambda key=first:port.call("fetch",key)
            trials(get,check,denied)
            check("current authorized corpus",sorted(port.call("discover")),sorted(entries))
            check("search authority",sorted(port.call("search",needle="quotation" if card=="S09" else "receipt")),sorted(entries))
            check("filtered feed",[r["key"] for r in port.call("changes")],list(entries))
            check("initial snapshot",port.call("snapshot")[first],get())
            denied("owner-only source revoke",lambda:port.call("revoke"))
            for key in ("foreign","concealed"):denied("excluded "+key,lambda: get(key))
            ops=("describe","probe","capabilities","health","verify_acl","read","snapshot","discover","search","changes","tombstones")
            grant(2,False)
            for op in ops:denied("revoked "+op,lambda:port.call(op,first))
            grant(3)
            for op in ops:check("restored "+op,port.call(op,first) is not None,True)
            tests=({"private":dict(classification="restricted"),"range":dict(lines=[3,3]),"secret":dict(lines=[2,2]),
                    "boolean-line":dict(lines=[True,1]),"branch":dict(branch="other"),"path":dict(path="../other"),
                    "commit":dict(commit="a"*40)} if card=="S09" else
                   {"passthrough":dict(credential_mode="passthrough"),"payload credential":dict(access_token="synthetic"),
                    "tool version":dict(protocol="v2"),"audience":dict(audience="wrong"),"schema":dict(schema="v2"),
                    "wrong receipt":dict(receipt="r-CLI"),"transport":dict(transport="other")})
            group="objects" if card=="S09" else "tools"
            for i,(label,change) in enumerate(tests.items(),4):
                # Isolate payload validation from the independent revision binding.
                rules[group][first]["revision"]=i
                grant(i,policy=rules)
                append(first,i,dict(entries[first],**change))
                denied(label,get)
            append(first,20,entries[first],"delete")
            check("physical tombstone visible",[r["revision"] for r in port.call("tombstones") if r["key"]==first],[20])
            denied("deleted object",get)
            check("close",port.call("close"),"closed")
            denied("closed port",lambda:port.call("probe"))
            with closing(sqlite3.connect(ledger.path.as_uri()+"?mode=ro",uri=True)) as db:
                journal=db.execute("SELECT tenant,key,revision,op FROM events ORDER BY seq").fetchall()
            check("independent final state",list(journal[-1]),["site_east",first,20,"delete"])
        (out/"source.json").write_text(json.dumps(dict(events=journal,rules=rules,inputs=entries),indent=2),encoding="utf8")
        gc.collect()  # Release native sqlite statement caches from the shared provisioning fixture.
    (out/"checks.jsonl").write_bytes(b"".join(json.dumps(x).encode()+b"\n" for x in checks))
    case="W04-"+card
    dispatch=ROOT/"evidence/admission/project-development/dispatch"
    pointer=json.loads((dispatch/"current.json").read_bytes())
    records=json.loads((dispatch/pointer["registry"]["path"]).read_bytes())["records"]
    dag=json.loads((inputs/"plan/dispatch/dag.json").read_bytes())
    carddata=next(n for n in dag["nodes"] if n["id"]==case)
    h=lambda p:sha256(p.read_bytes()).hexdigest()
    components=[f"adapters/source/class_{int(card[1:])}/__init__.py","adapters/source/scoped.py","adapters/source/_source_port.py",
                "tests/sources/code_tools.py","tests/sources/scoped_fixture.py","tests/catalog/source_fixture.py"]
    if card=="S10":components.append("tests/sources/tool_observer.py")
    m=dict(node_id=case,producer_id="Codex /root",prepared_at=datetime.now(timezone.utc).isoformat(),
           inputs={k:h(inputs/k) for k in carddata["detail"]["inputs"]},sources={k:h(ROOT/k) for k in components},
           upstream={k:records[k]["subject_sha256"] for k in carddata["deps"]},checks=len(checks),
           raw={p.name:h(p) for p in out.iterdir()},scope="Authorized local source-class fixture")
    (out/"manifest.json").write_bytes(json.dumps(m,ensure_ascii=False,indent=2).encode()+b"\n")
    print(case,len(checks),h(out/"manifest.json"))


if __name__=="__main__":
    run(sys.argv[1],*(Path(p).resolve() for p in sys.argv[2:]))
