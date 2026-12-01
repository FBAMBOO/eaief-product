"""Provision registered local workspaces with disposable synthetic source authority and one session per role."""
from contextlib import ExitStack,contextmanager
from hashlib import sha256
import json
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory
from threading import Event

from adapters.agent.reference.demo import demo
from adapters.agent.reference.http import serve
from adapters.agent.reference.session_store import encode
from eaief.ui import Workspace

ROOT=Path(__file__).resolve().parents[3]


def _verified(base,relative,pin):
    path=(base/relative).resolve()
    if not path.is_relative_to(base.resolve()):raise ValueError("Registered path outside its evidence root")
    raw=path.read_bytes()
    if sha256(raw).hexdigest()!=pin:raise ValueError("Registered workspace bytes changed: "+relative)
    return raw


def accepted_views(root=ROOT):
    folder=root/"evidence/admission/project-development/dispatch"
    index=json.loads((folder/"current.json").read_bytes())["registry"]
    registry=json.loads(_verified(folder,index["path"],index["sha256"]))
    selected=set()
    for node,record in registry["records"].items():
        if not node.startswith("W11-U") or record["status"]!="ACCEPTED":continue
        subject=record["evidence"]["subject"]
        if subject["sha256"]!=record["subject_sha256"]:raise ValueError("Wrong workspace subject")
        manifest=json.loads(_verified(folder,subject["path"],subject["sha256"]))
        view=node[4:]
        if manifest["node_id"]!=node or f"src/eaief/ui/view_{int(view[1:])}/__init__.py" not in manifest["components"]:
            raise ValueError("Missing registered view implementation")
        for path,digest in manifest["components"].items():
            if path.startswith("src/eaief/ui/") or path.startswith("tests/ui/") and path.endswith("_fixture.py"):
                _verified(root,path,digest)
        selected.add(view)
    return selected


def assemble(stack,env,inputs,pg,home,selected,tools):
    sys.path.insert(0,str(ROOT/"tests/ui"))
    views={}
    roles={}
    scopes={}
    def attach(key,view,people):
        views[key]=view
        for actor,role in people.items():
            if actor in roles and roles[actor]!=role:raise ValueError("Conflicting demo role")
            roles[actor]=role
            scopes.setdefault(actor,[]).append(key)
    if "U01" in selected:
        from eaief.ui.view_1 import TaskView
        v=TaskView(env["env"]["budget"],env["request"]["tenant"])
        actor="task-requester"
        v.execute(dict(actor=actor,role="requester",tenant=env["request"]["tenant"]),"create_task","first-task",0,dict(prompt="Verify productivity for October and November.",scope="Isolated case"))
        attach("U01",v,{actor:"requester","task-analyst":"analyst"})
    if "U02" in selected:
        from source_registry_fixture import register_sources
        v,people,_=register_sources(stack,inputs,pg,home/"sources")
        attach("U02",v,people)
    if "U03" in selected:
        from information_fixture import register_information
        v,people,_=register_information(stack,inputs,pg,home/"information")
        attach("U03",v,people)
    if "U05" in selected:
        from review_ops_fixture import register_review
        if any(value is None or not value.exists() for value in tools.values()):
            raise ValueError("U05 needs local --query-python, --dbt-python, --validator-python, --packages and --schemas")
        v,people,_=register_review(stack,inputs,pg,home/"review",**tools)
        attach("U05",v,people)
    if selected & {"U06","U07"}:
        from decision_fixture import DecisionsFixture
        folder=home/"decisions"
        folder.mkdir()
        decisions=DecisionsFixture(folder,env["execution"])
        if "U06" in selected:
            decisions.approval_request("local-approval")
            attach("U06",decisions.approval,{"approver-a":"approver"})
        if "U07" in selected:
            for key,state in (("local-pending","prepared"),("local-uncertain","unknown_effect"),("local-verified","verified")):
                decisions.operation(key,state)
            attach("U07",decisions.view7,{"operator":"operator"})
    if "U08" in selected:
        from knowledge_fixture import register_knowledge
        v,people,_=register_knowledge(stack,inputs,pg,home)
        attach("U08",v,people)
    if "U09" in selected:
        from review_ops_fixture import register_ops
        v,people,_=register_ops(inputs,home/"operations")
        attach("U09",v,people)
    if set(views)!=selected:raise ValueError("Registered workspace is missing its domain adapter")
    tokens={actor:secrets.token_urlsafe(32) for actor in roles}
    for actor,token in tokens.items():
        env["enroll"](actor,token,1,profile={"views":scopes[actor],"operations":[],"fields":[]},role=roles[actor])
    return Workspace(views),tokens,scopes


@contextmanager
def running(args):
    if args.session_file.exists() or not 0<=args.port<=65535:raise ValueError("Use a fresh session file and valid loopback port")
    selected=accepted_views()
    if not selected:raise ValueError("No reviewed workspace registered yet")
    tools={name:getattr(args,name) for name in ("query_python","dbt_python","validator_python","packages","schemas")}
    with ExitStack() as stack:
        home=Path(stack.enter_context(TemporaryDirectory(prefix="eaief-workspace-",ignore_cleanup_errors=True)))
        inputs,pg=args.inputs.resolve(),args.pg_bin.resolve()
        env=stack.enter_context(demo(inputs,pg,home/"host"))
        space,tokens,scopes=assemble(stack,env,inputs,pg,home,selected,tools)
        port=stack.enter_context(serve(env["host"],args.port,workspace=space))["port"]
        with args.session_file.open("xb") as file:
            stack.callback(args.session_file.unlink,missing_ok=True)
            file.write(encode(dict(port=port,actors=tokens,default=next(iter(tokens)))))
        yield dict(host=f"127.0.0.1:{port}",actors=scopes)


def launch(args):
    with running(args) as endpoint:
        print(json.dumps(endpoint,ensure_ascii=False),flush=True)
        try:Event().wait()
        except KeyboardInterrupt:pass
