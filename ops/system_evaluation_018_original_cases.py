"""Complete original AC03/AC05 controls on the corrected release, including the unit/effective date switch."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_corrective as fixes
cards=fixes.cards
def out(task):return fixes.folder(task)/"original-cases"

def version_pair(home,target):
    sys.path[:0]=[str(home/"src"),str(home/"tests/catalog"),str(home/"tests/knowledge")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from source_fixture import provision,claim,publish
    from eaief.catalog import Catalog
    from eaief.relations import Relations
    from authority_fixture import NativeKnowledge
    inputs=home/".runtime/verified";pg=Path(gettempdir())/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    t="site_east";name="Mass";terms=dict(name=name,grain="employee-day",domain="Operations")
    with TemporaryDirectory(prefix="e3units-",ignore_cleanup_errors=True) as temp:
        root=Path(temp).resolve()
        with provision(home,inputs,pg,root,mappings={"r":"relation","m":"mapping"}) as (clients,admin,independent,_):
            registry,store,refs=clients[t];cat={s:Catalog(store,registry,ref) for s,ref in refs.items()}
            def issue(src,key,version,when,start,end,data,field):
                signal=claim(data,version,when,start=start,end=end,field=field);del signal["known_until"]
                return publish(admin,t,src,key,signal)
            left=issue("file","counterpart",1,1,0,40,dict(**terms,unit="kg",value=7,identity={"namespace":"ontology","id":"item-A"}),"r")
            old=issue("sql","local",1,1,0,10,dict(**terms,unit="kg",value=7,identity={"namespace":"local","id":"42"}),"r")
            mapping="@mapping/"+json.dumps(["sql","local"],separators=(",",":"))
            consent=issue("api",mapping,1,1,0,40,dict(source_sha256=old,canonical="item-A"),"m")
            cat["api"].capture(mapping,1)
            rel=Relations({s:cat[s] for s in ("sql","file")},root/"relations.sqlite","mature",cat["api"])
            rel.observe("file","counterpart",1);rel.observe("sql","local",1)
            def observe(key,unit,tick):return rel.evaluate(key,name,unit,terms["grain"],terms["domain"],tick,12)
            initial=observe("initial","kg",8)
            new=issue("sql","local",2,9,10,40,dict(**terms,unit="lb",value=7,identity={"namespace":"local","id":"42"}),"r")
            rel.observe("sql","local",2)
            earlier=observe("earlier","kg",8);old_units=observe("current-kg","kg",12);new_units=observe("current-lb","lb",12)
            now_approval=cat["api"].resolve(mapping,"mapping",12,12)
            witness=independent.execute("select source_key,entity_id,revision,source_digest,body from eaief_catalog.source_evidence order by source_key,entity_id,revision").fetchall()
            rel.close()
            auth=NativeKnowledge(root,tenants=(t,));project=lambda role:auth.service(inputs,role,t);key="decision-mass-mapping"
            steps=[]
            for rev,record in [(1,initial),(2,dict(former=old_units,current=new_units))]:
                meta,body,val,app=auth.content(t,key,rev,text=json.dumps(record,sort_keys=True))
                project("author").feedback(meta,body);project("verifier").transition(key,rev,2,"verified",proof_ref=val)
                if rev==1:
                    first=app
                    project("business_approver").transition(key,1,3,"accepted",proof_ref=app);project("publisher").transition(key,1,4,"active")
                else:
                    for role,state,proof in (("business_approver","accepted",first),("publisher","active",None)):
                        try:project(role).transition(key,2,3,state,proof_ref=proof);status="allowed";why=None
                        except (ValueError,PermissionError) as exc:status="denied";why=str(exc)
                        steps.append(dict(role=role,requested=state,proof=proof,status=status,reason=why))
            with closing(sqlite3.connect(auth.state.as_uri()+"?mode=ro",uri=True)) as observer:
                history=observer.execute("select revision,state_revision,state,actor from history where knowledge_id=? order by revision,state_revision",(key,)).fetchall()
            checks=dict(original_mapped=set(initial["roots"])=={left,old} and initial["status"]=="candidate",
                history_preserved=earlier["roots"]==initial["roots"],new_units_separate=old_units["roots"]==[left] and new_units["roots"]==[new],
                old_mapping_still_scoped=now_approval["value"]["source_sha256"]==old!=new,
                old_approval_refused=all(s["status"]=="denied" for s in steps),one_original_active=[r[0] for r in history if r[2]=="active"]==[1])
            cards.atomic(target/"version-pair.json",cards.encoded(dict(native_records=witness,former=initial,historical=earlier,current_old_unit=old_units,current_new_unit=new_units,
                mapping_source_pin=consent,current_mapping=now_approval,facts=dict(left=left,old=old,new=new),replay=steps,knowledge_history=history,checks=checks)))

def execute(task):
    folder=out(task);folder.mkdir(exist_ok=True)
    panels={"W12-A03":"catalog_revisions","W12-A05":"gate_context"}
    entry="tests/system/acceptance/synthetic/"+panels[task]+".py"
    extra=[entry]+(cards.FIXTURES[1:] if task=="W12-A05" else [])
    path=folder/"protocol.json"
    plan=dict(revision="CR-F2-005",registered_at=json.loads(path.read_bytes())["registered_at"] if path.exists() else cards.now(),
        candidate=cards.ref(fixes.CANDIDATE),task=task,original_cases=cards.ref(cards.CARDS),runner=cards.ref(Path(__file__).resolve()),
        assets=[cards.ref(cards.ROOT/k) for k in extra],withdrawal_runner=cards.ref(cards.ROOT/"ops/system_context_withdrawal.py") if task=="W12-A05" else None,fixed_correction_protocol=cards.ref(fixes.folder(task)/"protocol.json"),
        rule="Re-run recorded original gate and catalog panels on this archive. For A03 change just the source-side unit and valid interval, leave original entity mapping approval live, and try it on the new content revision; independent native roots and approval history should show no merged pair or new publication.")
    if path.exists():assert json.loads(path.read_bytes())==plan
    else:cards.atomic(path,cards.encoded(plan))
    if (folder/"result.json").exists():return
    with TemporaryDirectory(prefix="e3case-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();cards.candidate_env.CANDIDATE=fixes.CANDIDATE;cards.candidate_env.stage(home,"trial")
        for name in extra:
            file=home/name
            if not file.exists():file.parent.mkdir(parents=True,exist_ok=True);os.link(cards.ROOT/name,file)
            assert sha256(file.read_bytes()).digest()==sha256((cards.ROOT/name).read_bytes()).digest()
        cmds=[[home/entry,folder/"native"]]
        if task=="W12-A03":cmds.append([__file__,home,folder])
        else:
            gate_runner=cards.ROOT/"ops/system_context_withdrawal.py"
            observer=folder/"withdrawal";observer.mkdir(exist_ok=True)
            cmds.append([gate_runner,home,observer,home/cards.FIXTURES[-1]])
        operations=[]
        for index,args in enumerate(cmds):
            start=cards.now()
            p=subprocess.run([cards.SERVICE,"-I","-B","-X","utf8",*args],cwd=home,capture_output=True)
            record=dict(start=start,end=cards.now(),code=p.returncode,stderr=p.stderr.decode("utf8","replace"),stdout=p.stdout.decode("utf8","replace"))
            cards.atomic(folder/(str(index)+"-operation.json"),cards.encoded(record));operations.append(record)
            if p.returncode:raise RuntimeError(record["stderr"][-900:])
    checks=json.loads((folder/"native/checks.json").read_bytes())
    if task=="W12-A03":
        novel=folder/"version-pair.json";extra_out=all(json.loads(novel.read_bytes())["checks"].values())
    else:
        novel=folder/"withdrawal/observations.json";r=json.loads(novel.read_bytes());extra_out=r["received_before"]==r["received_after"] and bool(r["old_context"])
    cards.atomic(folder/"result.json",cards.encoded(dict(protocol=cards.ref(path),native=cards.ref(folder/"native/native.json"),
        checks=cards.ref(folder/"native/checks.json"),extra=cards.ref(novel),passes=sum(r["actual"]==r["expected"] for r in checks),total=len(checks),
        current_candidate=all(r["actual"]==r["expected"] for r in checks) and extra_out,operations=operations)))
if __name__=="__main__":
    if len(sys.argv)==3:version_pair(Path(sys.argv[1]),Path(sys.argv[2]))
    else:execute(sys.argv[1])
