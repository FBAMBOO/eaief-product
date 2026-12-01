"""Ordinary internal integration regression through the selected broker, source, reconciler and read-only hosts."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from runtime import load_product


def run(build,inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(name,got,want):
        checks.append(dict(test=name,observed=got,expected=want,passed=got==want))
        if got!=want:raise AssertionError(checks[-1])
    def write(name,obj):
        (out/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+"\n","utf8")
    def sqlite(path,query):
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:return db.execute(query).fetchall()
    with load_product(build) as repo,TemporaryDirectory(prefix="eaief-contract-run-",ignore_cleanup_errors=True) as work:
        from adapters.agent.reference.demo import demo
        from adapters.agent.reference import credential_hash
        from adapters.agent.reference.http import serve
        from adapters.agent.reference.sdk import HostClient
        from adapters.agent.modes import initialize,ModeRouter,SHAPES,MODES
        from adapters.agent.modes.transports import WorkQueue,invoke,network
        from eaief.execution import ConditionalSource,adopt,install_contract_schema,pin
        from eaief.reconciliation import Reconciler
        work=Path(work)
        with demo(inputs,pg,work/"host") as env,serve(env["host"]) as core:
            f=env["execution"];q=env["request"];tenant=q["tenant"];broker=f["client"]()
            check("factory selects the corrected native source",type(broker.source) is ConditionalSource,True)
            check("normal package import location",Path(sys.modules[ConditionalSource.__module__].__file__).is_relative_to(repo),True)
            schema=install_contract_schema(f["admin"])
            check("idempotent registered source schema",len(schema),64)
            with f["witness"]() as db:
                rows=db.execute("SELECT canonical_body,digest FROM eaief_exec.adopted_intents WHERE tenant=%s AND target_id=%s",
                                (tenant,q["target"])).fetchall()
                check("normal host bootstrap persisted exactly one scoped business intent",len(rows),1)
                base=json.loads(bytes(rows[0][0]))
                check("real source-pinned normal request",[pin(base),base["idempotency_key"]],[q["plan_sha256"],q["intent"]])
            def witness(target):
                with f["witness"]() as db:
                    state=db.execute("SELECT value,revision,plan_sha256 FROM eaief_exec.targets WHERE tenant=%s AND id=%s",(tenant,target)).fetchone()
                    marks=db.execute("SELECT intent,operation,before_value,after_value,revision FROM eaief_exec.receipts WHERE tenant=%s AND id=%s ORDER BY revision",
                                     (tenant,target)).fetchall()
                    return dict(role=db.execute("SELECT current_user").fetchone()[0],valrev=list(state[:2]),plan=state[2],effects=[list(x) for x in marks])
            native=witness(q["target"])
            check("host normal request real initial readback",native["effects"],[[q["intent"],"set_quantity",0,7,2]])
            key="contract-integration-order";f["register"](key)
            plan=deepcopy(base)
            plan["target_ref"]["id"]=key
            plan["scope"]["resource_ids"]=[key]
            plan["expected_effect"].update(target=key,after_value=5)
            plan["parameters"]["quantity"]=5
            plan["idempotency_key"]="scoped-set"
            adopted=adopt(f["admin"],f["val"]["registry"],tenant,key,plan)
            req=f["request"](key,plan["idempotency_key"],value=5,plan_sha256=adopted)
            def approve(request):
                ref=f["validated"](request)
                return ref,f["approve"](request,ref)
            before=witness(key)
            wrong=req|dict(intent="other-ordinary-key")
            check("signed request inconsistent with the registered business key",broker.submit(wrong,*approve(wrong)),"denied")
            check("denied input left the independent business source unchanged",witness(key),before)
            failed=deepcopy(plan);failed["expected_effect"]["after_value"]=9
            try:adopt(f["admin"],f["val"]["registry"],tenant,key,failed)
            except ValueError:invalid=True
            else:invalid=False
            check("inconsistent proposed contract fails before adoption",invalid,True)
            check("no source pointer change",witness(key)["plan"],adopted)
            ref,sign=approve(req)
            rec=Reconciler(broker)
            check("Reconciler preserves initial intent",rec.prepare(req),"prepared")
            check("normal source receipt",broker.submit(req,ref,sign),"accepted")
            check("transport receipt before independent source check",broker.status(tenant,req["intent"])["state"],"accepted")
            check("reconciliation from a new normal broker",Reconciler(f["client"]()).reconcile(tenant,req["intent"]),"verified")
            check("same input after reopening",f["client"]().submit(req,ref,sign),"verified")
            final=witness(key)
            check("one native conditional write survives all reopens",final["effects"],[[req["intent"],"set_quantity",0,5,2]])
            client=HostClient(core["port"],env["tokens"]["agent-one"])
            response=client.request("read_operation",{"generation":1,"fields":["operation_state"]})
            check("independent ordinary host HTTP read",response["body"]["projection"],{"operation_state":"verified"})
            mode_path=work/"routes.sqlite";initialize(mode_path)
            token=env["tokens"]["agent-one"];actor="agent-one";credential=credential_hash(token)
            def no_inference(_):raise AssertionError("A read-only source check attempted model inference")
            router=ModeRouter(mode_path,env["host"],core["port"],no_inference,model_destination="disabled-for-read")
            queue=WorkQueue(work/"queue.sqlite",router,{credential:token}.get)
            cells=[]
            with network(router) as ports,closing(sqlite3.connect(mode_path,isolation_level=None)) as policy:
                for shape in SHAPES:
                    for mode in MODES:
                        policy.execute("INSERT INTO routes VALUES(?,?,?,?,?,?,?,?,?)",(tenant,actor,credential,1,shape,mode,1,1,"disabled-for-read"))
                        args=dict(trace="w09-"+str(len(cells)),generation=1)
                        if shape=="embedded":response=router.call(token,shape,mode,"inspect_tool",args)
                        elif shape=="orchestration":
                            ticket=queue.enqueue(token,mode,"inspect_tool",args)
                            queue.work(ticket)
                            response=queue.result(token,ticket)
                        else:response=invoke(ports[shape],token,mode,"inspect_tool",args)
                        check(shape+"/"+mode+" read-only tracked source",response["projection"],{"operation_state":"verified"})
                        cells.append(dict(shape=shape,mode=mode,response=response))
            observations=sqlite(mode_path,"SELECT shape,mode,op,result FROM observations ORDER BY seq")
            check("all twelve host shapes independently journaled the scoped read",len(set(observations)),12)
            check("downstream reads do not add source effects",witness(q["target"]),native)
            write("sources.json",dict(bootstrap=native,before=before,after=final,adoption=adopted))
            write("host.json",dict(cells=cells,mode_journal=observations))
    write("checks.json",checks)
    evidence={p.name:sha256(p.read_bytes()).hexdigest() for p in out.iterdir() if p.is_file()}
    write("verification.json",dict(subject_sha256=sha256(build.read_bytes()).hexdigest(),producer_id="Codex /root/core",
          at=datetime.now(timezone.utc).isoformat(),assertions=len(checks),evidence=evidence,
          command="Internal broker integration, reconciler and read-only operations on 4x3 normal W11 entry modes."))
    print(len(checks),sha256((out/"verification.json").read_bytes()).hexdigest())


if __name__=="__main__":run(*(Path(a).resolve() for a in sys.argv[1:]))
