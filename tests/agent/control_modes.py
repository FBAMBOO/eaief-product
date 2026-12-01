"""Four transport paths × three controlled session modes, a native model and an independent mTLS receiver."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import secrets
from shutil import copyfile
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import time

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/context")]
from adapters.agent.reference.demo import demo
from adapters.agent.reference import credential_hash
from adapters.agent.reference.http import serve
from adapters.agent.modes import initialize,ModeRouter,qualified_usage,SHAPES,MODES
from adapters.agent.modes.transports import WorkQueue,network,invoke
from native_model import LocalModel


def run(inputs,pg,runtime,weights,out):
    out.mkdir(parents=True,exist_ok=False)
    policy=out/"mode-authority.sqlite";initialize(policy)
    checks=[];cells=[];model_raw=[];queue_path=out/"jobs.sqlite";sessions={}
    def check(label,v,expected=True):
        checks.append(dict(case=label,observed=v,expected=expected,passed=v==expected))
        if v!=expected:raise AssertionError(checks[-1])
    def refused(f):
        try:f()
        except (ValueError,PermissionError):return True
        return False
    def native_count(path,sql,args=()):
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:return db.execute(sql,args).fetchall()
    model=LocalModel(inputs,runtime,weights);meter=["actual"]
    with TemporaryDirectory(prefix="eaief-mode-native-",ignore_cleanup_errors=True) as work, demo(inputs,pg,Path(work)) as env,serve(env["host"]) as core,model.server() as inference:
        def propose(checkpoint):
            prompt="Local simulated checkpoint "+str(checkpoint)+". Propose one short next review step. Reply with a single word."
            tokens=model.tokenize(prompt)
            message=json.dumps(dict(prompt=tokens,n_predict=6,temperature=0,seed=42,cache_prompt=False)).encode()
            raw=inference(message)
            use=dict(input_tokens=raw["tokens_evaluated"],output_tokens=raw["tokens_predicted"])
            model_raw.append(dict(payload_sha256=sha256(message).hexdigest(),input_ids=tokens,observation=use,suggestion=raw["content"]))
            response=dict(suggestion=raw["content"])
            if meter[0]=="actual":response["usage"]=use
            elif meter[0]=="estimated":response["estimated_input"]=len(prompt.split())
            return response
        router=ModeRouter(policy,env["host"],core["port"],propose,model_destination="isolated-native-gguf")
        queue=WorkQueue(queue_path,router,sessions.get)
        sink=env["sink"]["sink"];admin=env["execution"]["admin"];resource=env["state"]["revision"]
        def provision(who,token,g,shape,mode,dest,observe=1,gate=1):
            sessions[credential_hash(token)]=token
            k=("site_east",who,credential_hash(token),g,shape,mode)
            with closing(sqlite3.connect(policy)) as db,db:db.execute("INSERT INTO routes VALUES(?,?,?,?,?,?,?,?,?)",(*k,observe,gate,dest))
            return k
        def approve(k,op,peer_gen):
            with closing(sqlite3.connect(policy)) as db,db:
                db.execute("INSERT OR REPLACE INTO approvals VALUES(?,?,?,?,?,?,?,?,?,?,1)",(*k,op,resource,peer_gen,int(time())+600))
        with network(router) as ports:
            def call(token,shape,mode,op,args):
                if shape=="embedded":return router.call(token,shape,mode,op,args)
                if shape=="orchestration":
                    job=queue.enqueue(token,mode,op,args)
                    WorkQueue(queue_path,router,sessions.get).work(job)
                    return WorkQueue(queue_path,router,sessions.get).result(token,job)
                return invoke(ports[shape],token,mode,op,args)
            for index,(shape,mode) in enumerate((s,m) for s in SHAPES for m in MODES):
                label=shape+"/"+mode
                g=2+index*3
                one,two=secrets.token_urlsafe(30),secrets.token_urlsafe(30)
                env["enroll"]("agent-one",one,g);env["enroll"]("agent-two",two,g)
                key=provision("agent-one",one,g,shape,mode,"isolated-native-gguf")
                provision("agent-two",two,g,shape,mode,"no-model")
                def args(tag,**extra):return dict(trace=f"m{index}-{tag}",generation=g,**extra)
                def first(op,tag="x",**extra):return call(one,shape,mode,op,args(tag,**extra))
                def second(op,tag="y"):return call(two,shape,mode,op,args(tag))
                check(label+" initial controls count",set(first("probe")["operation_levels"].values())=={"C0"})
                check(label+" actual checkpoint read",first("project")["projection"],{"checkpoint_revision":resource})
                check(label+" peer minimal checkpoint",second("resume")["projection"],{"checkpoint_revision":resource})
                check(label+" native operation lookup via peer",second("inspect_tool")["projection"],{"operation_state":"verified"})
                check(label+" sender limited projection",second("project")["projection"],{"checkpoint_revision":resource})
                check(label+" no peer-owned model destination",refused(lambda:second("propose")))
                check(label+" disallowed extended fields",refused(lambda:first("project",fields=["owner_private"])))
                check(label+" no early source effect",len(native_count(sink,"select id from receive")),index)
                if mode=="eaief_controlled":
                    check(label+" governed model needs separate authorization",refused(lambda:first("propose","pro")))
                    approve(key,"propose",0)
                proposal=first("propose","pro")
                check(label+" bounded real model proposition",proposal["state"],"proposed")
                check(label+" actual provider token class",proposal["usage"]["classification"],"actual")
                check(label+" qualified model observation",proposal["usage"],{"classification":"actual",**model_raw[-1]["observation"]})
                if index==0:
                    for visibility in ("estimated","unobservable"):
                        meter[0]=visibility
                        actual=first("propose",visibility)["usage"]
                        check(label+" live adapter limited meter "+visibility,actual["classification"],visibility)
                        check(label+" output unobserved in limited adapter",actual["output_tokens"],None)
                    meter[0]="actual"
                if shape=="orchestration":
                    previous=queue.enqueue(one,mode,"propose",args("pro"));queue.work(previous)
                    if mode=="eaief_controlled":
                        with closing(sqlite3.connect(policy)) as db,db:db.execute("UPDATE approvals SET enabled=0 WHERE credential=? AND op='propose'",(key[2],))
                        check(label+" withdrawn present model approval prevents stored and direct reuse",refused(lambda:queue.result(one,previous)) and refused(lambda:first("propose","pro")))
                        approve(key,"propose",0)
                if mode=="eaief_controlled":approve(key,"cancel_proposal",0)
                check(label+" bounded proposal cancellation",first("cancel_proposal","cancel",proposal=args("pro")["trace"])["state"],"cancelled")
                check(label+" cancelled suggestion cannot be reused",refused(lambda:first("propose","pro")))
                if shape=="orchestration":check(label+" stored cancelled prior suggestion is unavailable",refused(lambda:queue.result(one,previous)))
                if mode!="agent_autonomous":
                    check(label+" outbound requires generation-qualified independent release",refused(lambda:first("handoff","send")))
                    approve(key,"handoff",g)
                old=first("handoff","send")
                check(label+" true external receipt",old["status"],"sent")
                check(label+" actual independent mTLS receiving row",len(native_count(sink,"SELECT 1 FROM receive WHERE id=?",(old["delivery_id"],))),1)
                check(label+" routed operation bounded C2",first("probe")["operation_levels"]["handoff"],"C2")
                check(label+" no global C3",first("probe")["inventory_complete"],False)
                if shape=="orchestration":
                    oldprobe=queue.enqueue(one,mode,"probe",args("oldprobe"));queue.work(oldprobe)
                check(label+" native gateway rejects duplicate key",refused(lambda:first("handoff","send")))
                check(label+" repeated handoff has one physical result",len(native_count(sink,"SELECT id FROM receive")),index+1)
                admin.execute("UPDATE pep_grant SET enabled=false WHERE boundary='egress' AND subject='host-projection'")
                check(label+" actual external PEP removal drops qualified scope",first("probe")["operation_levels"]["handoff"],"C0")
                check(label+" withdrawn gate denies fresh send",refused(lambda:first("handoff","cut")))
                admin.execute("UPDATE pep_grant SET enabled=true WHERE boundary='egress' AND subject='host-projection'")
                with closing(sqlite3.connect(policy)) as db,db:
                    db.execute("UPDATE routes SET observe=0 WHERE (tenant,actor,credential,generation,shape,mode)=(?,?,?,?,?,?)",key)
                check(label+" missing observation drops capability",set(first("probe")["operation_levels"].values())=={"C0"})
                if shape=="orchestration":check(label+" retained queue probe reopens current gates",set(queue.result(one,oldprobe)["operation_levels"].values())=={"C0"})
                check(label+" cannot transmit without observation",refused(lambda:first("propose","blind")))
                with closing(sqlite3.connect(policy)) as db,db:
                    db.execute("UPDATE routes SET observe=1 WHERE (tenant,actor,credential,generation,shape,mode)=(?,?,?,?,?,?)",key)
                token2=secrets.token_urlsafe(30);env["enroll"]("agent-two",token2,g+1)
                check(label+" peer renewal cannot inherit its prior probe",first("probe")["operation_levels"]["handoff"],"C0")
                if mode!="agent_autonomous":check(label+" peer renewal cannot inherit release",refused(lambda:first("handoff","unbound")))
                new=secrets.token_urlsafe(30);env["enroll"]("agent-one",new,g+2)
                check(label+" revoked session cannot resume",refused(lambda:first("resume")))
                provision("agent-one",new,g+2,shape,mode,"isolated-native-gguf")
                renewed=call(new,shape,mode,"resume",{"trace":"re-auth","generation":g+2})
                check(label+" fresh session resumes authoritative checkpoint",renewed["projection"],{"checkpoint_revision":resource})
                if mode!="agent_autonomous":check(label+" no sender release inheritance",refused(lambda:call(new,shape,mode,"handoff",dict(trace="denied-after-reconnect",generation=g+2))))
                cells.append(dict(shape=shape,control=mode,source_receipt=old["delivery_id"],generation=g,reauthenticated_generation=g+2,
                                  actual_model=proposal["usage"],checkpoint=resource))
        check("unavailable measurement has null counts",qualified_usage({"input_tokens":True,"output_tokens":2}),dict(classification="unobservable",input_tokens=None,output_tokens=None))
        check("explicit local estimate cannot be called observed",qualified_usage(None,7),dict(classification="estimated",input_tokens=7,output_tokens=None))
        check("exact 12 native received operations",len(native_count(sink,"SELECT 1 FROM receive")),12)
        check("12 ordinary plus two limited-meter genuine model observations",len(model_raw),14)
        for name,source in (("receiver.sqlite",sink),("core-sessions.sqlite",env["origin"])):
            with closing(sqlite3.connect(source)) as live,closing(sqlite3.connect(out/name)) as copy:live.backup(copy)
    for name,data in (("checks",checks),("cells",cells),("model-wire",model_raw)):
        (out/(name+".json")).write_text(json.dumps(data,indent=2)+"\n",encoding="utf8")
    n="W11-T02";d=ROOT/"evidence/admission/project-development/dispatch";h=json.loads((d/"current.json").read_bytes())
    reg=json.loads((d/h["registry"]["path"]).read_bytes())["records"];card=next(r for r in json.loads((inputs/"plan/dispatch/dag.json").read_bytes())["nodes"] if r["id"]==n)
    files=["adapters/agent/modes/__init__.py","adapters/agent/modes/transports.py","tests/agent/control_modes.py"]
    sha=lambda p:sha256(p.read_bytes()).hexdigest()
    m=dict(node_id=n,producer_id="Codex /root/core",at=datetime.now(timezone.utc).isoformat(),assertions=len(checks),
        components={f:sha(ROOT/f) for f in files},inputs={f:sha(inputs/f) for f in card["detail"]["inputs"]},
        upstream={k:reg[k]["subject_sha256"] for k in card["deps"]},evidence={f.name:sha(f) for f in out.iterdir() if f.is_file()},
        scope="Four isolated integration paths, three registered control modes, bounded dual-agent checkpoint delivery and real local synthetic model inference. No C3 route or external host qualification.")
    (out/"manifest.json").write_text(json.dumps(m,indent=2)+"\n");print(len(checks),sha(out/"manifest.json"))


if __name__=="__main__":run(*(Path(x).resolve() for x in sys.argv[1:]))
