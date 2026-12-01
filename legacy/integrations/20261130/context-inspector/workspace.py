"""Run all nine views on loopback, adding the synthetic read-only U04 to the reviewed resource build."""
import argparse
from contextlib import closing, contextmanager, ExitStack
from hashlib import sha256
import json
import importlib
import importlib.util
from pathlib import Path
import runpy
import secrets
import shutil
import sqlite3
import sys
from tempfile import gettempdir, TemporaryDirectory
from threading import Event
from time import time
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = ROOT/"integrations/20261126/W12-T08-context-v2"
DEFAULT_SESSION = Path(gettempdir())/"eaief-inspector-20261130.session"


def check_base(reviewed=False):
    revisions_file=HERE/"development-components.json"
    if sha256(revisions_file.read_bytes()).hexdigest()!="cbebdeb1f4f7b0648405e451aca86a0b6f47263484f71f2937f876b3bfd83c17":
        raise ValueError("Development component manifest changed")
    revision=json.loads(revisions_file.read_bytes())
    if sha256((BASE/"build.json").read_bytes()).hexdigest()!=revision["base_sha256"]:
        raise ValueError("The reviewed resource build changed")
    lock=json.loads((BASE/"build.json").read_bytes())
    replaced=revision["replacements"]
    files={BASE/"launch.py":lock["launcher_sha256"],BASE/"overlay.zip":lock["archive_sha256"]}
    for name,pin in lock["base_components"].items():
        if name in replaced:
            entry=replaced[name]
            if entry["reviewed_sha256"]!=pin:raise ValueError("Replacement has the wrong predecessor")
            path=HERE/entry["reviewed_file"] if reviewed else ROOT/name
            files[path]=pin if reviewed else entry["development_sha256"]
        else:files[ROOT/name]=pin
    router_name="integrations/20261130/context-inspector/reviewed_workflow.py"
    router=ROOT/router_name
    if reviewed:files[router]=revision["added"][router_name]
    else:files.update({ROOT/path:pin for path,pin in revision["added"].items()})
    for file,pin in files.items():
        if sha256(file.read_bytes()).hexdigest()!=pin:raise ValueError("Workspace component changed: "+file.name)
    sys.path[:0]=[str(BASE/"overlay.zip"),str(ROOT),str(ROOT/"src"),str(ROOT/"tests/catalog"),str(ROOT/"tests/sources")]
    for name,entry in replaced.items():
        if "module" not in entry:
            continue
        module=entry["module"]
        source=(HERE/entry["reviewed_file"] if reviewed else ROOT/name).resolve()
        current=sys.modules.get(module)
        if current is not None:
            if Path(current.__file__).resolve()!=source:raise RuntimeError("Start the selected workspace build in its own process")
        elif reviewed:
            locations=[str(source.parent)] if name.endswith("/__init__.py") else None
            spec=importlib.util.spec_from_file_location(module,source,submodule_search_locations=locations)
            current=importlib.util.module_from_spec(spec)
            sys.modules[module]=current
            spec.loader.exec_module(current)
        else:
            current=importlib.import_module(module)
            if Path(current.__file__).resolve()!=source:raise RuntimeError("Loaded a different component than the selected build")
    fixture=sys.modules.get("workflow_fixture")
    if reviewed:
        if fixture is None:
            spec=importlib.util.spec_from_file_location("workflow_fixture",router)
            fixture=importlib.util.module_from_spec(spec)
            spec.loader.exec_module(fixture)
            fixture.bind_source_connections(sys.modules["source_fixture"])
            sys.modules["workflow_fixture"]=fixture
        elif Path(fixture.__file__).resolve()!=router:
            raise RuntimeError("Start the selected workspace build in its own process")
    elif fixture is not None and Path(fixture.__file__).resolve()==router:
        raise RuntimeError("Start the selected workspace build in its own process")
    return revision


def attach(source,view):
    from eaief.ui.view_4 import ContextInspector

    def visible(principal):
        try:
            with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as db:
                return dict(db.execute("""SELECT task,revision FROM inspector_access WHERE tenant=? AND actor=?
                           AND role=? AND enabled=1 AND expires>?""",
                           (principal["tenant"],principal["actor"],principal["role"],int(time()))))
        except sqlite3.Error as exc:
            raise RuntimeError("Inspector access authority unavailable") from exc

    def read(principal,task):
        # U04 reads the existing native M05/M09 session. Only the owner can prepare a new context via U05.
        from overlay import ACTOR
        from bindings import read_policy
        owner=dict(tenant=principal["tenant"],actor=ACTOR,role="requester")
        def reopen():
            read_policy(source,owner)
            resource=view.prior.resources
            tasks=[r for r in resource.tasks.list(owner) if r["id"]==task]
            with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as db:
                entry=db.execute("""SELECT body FROM current_sources WHERE tenant=? AND actor=? AND task=? AND enabled=1""",
                                 (owner["tenant"],ACTOR,task)).fetchone()
                if not entry or not tasks:
                    raise PermissionError("Source or task no longer visible")
                pin=sha256(entry[0]).hexdigest()
                gold=db.execute("""SELECT gold FROM resource_oracles WHERE tenant=? AND actor=? AND task=? AND source_sha256=?""",
                                (owner["tenant"],ACTOR,task,pin)).fetchone()
            cache_key=(owner["tenant"],ACTOR,task,tasks[0]["revision"],pin,sha256(gold[0]).hexdigest() if gold else "")
            result=view.service.sessions.get(cache_key)
            if not result:
                return {"task_id":task}
            chain,confirm=result
            if confirm is not None:
                confirm()
            return chain
        try:
            return view.pool.submit(reopen).result()
        except sqlite3.Error as exc:
            raise RuntimeError("Context source unavailable") from exc
    return ContextInspector(visible,read,source.with_name("inspector-versions.sqlite"))


def defaults():
    temp=Path(gettempdir())
    return dict(inputs=ROOT/".runtime/verified",pg_bin=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",
                query_python=temp/"e3q11a/dbt/python.exe",dbt_python=temp/"e3q11c/dbt/python.exe",
                validator_python=Path(shutil.which("python") or sys.executable),
                packages=temp/"eaief_e2_reportviewer_packages",schemas=temp/"eaief-e3-rdl-schema-1125")


@contextmanager
def running(home,paths,port=0,*,reviewed=False):
    check_base(reviewed=reviewed)
    from adapters.agent.reference.demo import demo
    from eaief.ui.demo import accepted_views,assemble
    from eaief.ui.__main__ import http
    from overlay import ACTOR,TENANT,SAMPLE,provisions,running as resource_workspace
    with ExitStack() as stack:
        env=stack.enter_context(demo(paths["inputs"],paths["pg_bin"],home/"host"))
        selected=accepted_views()
        tools={k:paths[k] for k in ("query_python","dbt_python","validator_python","packages","schemas")}
        space,tokens,scopes=assemble(stack,env,paths["inputs"],paths["pg_bin"],home,selected,tools)
        source=home/"inspector-source.sqlite"
        with ZipFile(BASE/"overlay.zip") as archive:
            provisions(source,archive.read("sample.json"))
        state=stack.enter_context(resource_workspace(stack,env,space,tokens,source,port,paths["inputs"],paths["pg_bin"],home))
        actors={"context-requester":"requester","context-auditor":"auditor"}
        with closing(sqlite3.connect(source)) as db,db:
            db.execute("""CREATE TABLE inspector_access(tenant TEXT,actor TEXT,role TEXT,task TEXT,enabled INTEGER,
                          revision INTEGER,expires INTEGER,PRIMARY KEY(tenant,actor,role,task)) STRICT""")
            for name,role in actors.items():
                db.execute("INSERT INTO inspector_access VALUES (?,?,?,?,1,1,?)",(TENANT,name,role,SAMPLE,int(time())+3600))
                token=secrets.token_urlsafe(32)
                env["enroll"](name,token,1,profile={"views":["U04"],"operations":[],"fields":[]},role=role)
                tokens[name]=token
                scopes[name]=["U04"]
        space.views["U04"]=attach(source,space.views["U05"])
        scopes[ACTOR]=["U01","U05"]
        # Prepare the registered synthetic sample through its authenticated owner operation.
        code,raw,_=http(state["port"],tokens[ACTOR],"/api/views/U05")
        if code!=200:
            raise ValueError("Resource task unavailable")
        row,=(r for r in json.loads(raw)["items"] if r["id"]==SAMPLE)
        action=dict(operation="impact",record_id=SAMPLE,revision=row["revision"],parameters={})
        status,body,_=http(state["port"],tokens[ACTOR],"/api/views/U05",action)
        if status!=200 or json.loads(body)["result"]["summary"]["context_chain"]["status"]!="pending_human_decision":
            raise ValueError("Current native resource package could not be prepared")
        yield state|{"default":"context-requester"},source,space,scopes


def main():
    if len(sys.argv)>1 and sys.argv[1] in {"query","action","open"}:
        sys.path[:0]=[str(ROOT),str(ROOT/"src")]
        if "--session-file" not in sys.argv and "--port" not in sys.argv:
            sys.argv.extend(["--session-file",str(DEFAULT_SESSION)])
        from eaief.ui.__main__ import main as client
        return client()
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("command",choices=["serve"])
    p.add_argument("--reviewed-components",action="store_true",help="Reopen the two historical component revisions for comparison")
    p.add_argument("--session-file",type=Path,default=DEFAULT_SESSION)
    p.add_argument("--port",type=int,default=0)
    for k,v in defaults().items():
        p.add_argument("--"+k.replace("_","-"),type=Path,default=v)
    args=p.parse_args()
    if args.session_file.exists() or not 0<=args.port<=65535:
        raise ValueError("Choose an unused session path and a loopback port")
    with TemporaryDirectory(prefix="eaief-u04-",ignore_cleanup_errors=True) as home:
        paths={k:getattr(args,k).resolve() for k in defaults()}
        with running(Path(home),paths,args.port,reviewed=args.reviewed_components) as (state,_,space,scopes):
            from adapters.agent.reference.session_store import encode
            with args.session_file.open("xb") as f:
                f.write(encode(state))
            try:
                print(json.dumps(dict(host="127.0.0.1:"+str(state["port"]),views=sorted(space.views),actors=scopes,
                                      session=str(args.session_file)),ensure_ascii=False),flush=True)
                Event().wait()
            except KeyboardInterrupt:
                pass
            finally:
                args.session_file.unlink(missing_ok=True)


if __name__=="__main__":
    main()
