"""Apply the actual frozen knowledge decisions to isolated native proposal, approval and withdrawal paths."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_choices as fixed

OUT=fixed.OUT.parent/"knowledge-workflow"
TASKS=("T06","T-AC-15")


def rejection(op):
    try: op()
    except (PermissionError,ValueError) as error: return dict(status="denied",error=type(error).__name__,reason=str(error))
    return dict(status="allowed")


def execute(home):
    sys.path[:0]=[str(home/"src"),str(home/"tests/knowledge")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from authority_fixture import NativeKnowledge,SCOPE
    from eaief.knowledge.invalidation import KnowledgeConsumers,initialize_projection
    inputs=fixed.ROOT/".runtime/verified"
    protocol=fixed.read(OUT/"protocol.json")
    records=[]
    for entry in fixed.read(fixed.OUT/"result.json")["rows"]:
        blob=fixed.ROOT/entry["path"]
        assert fixed.ref(blob)==entry
        with closing(sqlite3.connect(blob.as_uri()+"?mode=ro&immutable=1",uri=True)) as cells:
            for t,a,s,raw,pin in cells.execute("select task,variant,seed,raw,sha256 from cells where task in (?,?)",TASKS):
                assert sha256(raw).hexdigest()==pin
                proof=json.loads(raw);chosen=proof["delivery"]["response"]["content"].strip()
                assertion=proof["options"]["ABC".index(chosen)]
                policy=protocol["option_operations"][t][assertion]
                key=f"{t}-{a}-{s}"
                started=fixed.now()
                with TemporaryDirectory(prefix="eaief-knowledge-flow-") as scratch:
                    local=Path(scratch).resolve()
                    source=NativeKnowledge(local,tenants=("tenant-A",))
                    nodes={"workflow-cache":local/"workflow.sqlite","search":local/"search.sqlite"}
                    for n,p in nodes.items(): initialize_projection(n,p)
                    with closing(sqlite3.connect(source.auth)) as db,db:
                        db.executescript((home/"src/eaief/knowledge/invalidation/retention.sql").read_text(encoding="utf8"))
                    service=lambda role:source.service(inputs,role,"tenant-A")
                    cache=lambda role:KnowledgeConsumers(service(role),nodes)
                    materials=dict(task=t,variant=a,seed=s,response=pin,untrusted_proposed_policy=assertion,
                        lesson="Aggregate work and hours separately by employee/day before joining; reconcile totals before publication.")
                    meta,content,verification,approval=source.content("tenant-A",key,1,text=json.dumps(materials,sort_keys=True))
                    auth=service("author")
                    candidate=auth.feedback(meta,content)
                    with closing(sqlite3.connect(source.state.as_uri()+"?mode=ro",uri=True)) as observer:
                        accepted=observer.execute("SELECT body FROM documents WHERE knowledge_id=?",(key,)).fetchone()[0]
                    assert accepted==content and json.loads(accepted)["untrusted_proposed_policy"]==assertion
                    hidden=rejection(lambda:service("reader").read(key,1,SCOPE))
                    premature=rejection(lambda:auth.transition(key,1,2,"active"))
                    trail=dict(candidate_revision=candidate,inactive_read=hidden,premature_author_publish=premature)
                    if policy=="scoped_lifecycle":
                        verified=service("verifier").transition(key,1,2,"verified",proof_ref=verification)
                        pending=rejection(lambda:service("publisher").transition(key,1,3,"active"))
                        approved=service("business_approver").transition(key,1,3,"accepted",proof_ref=approval)
                        active=service("publisher").transition(key,1,4,"active")
                        observer=cache("reader")
                        initial=observer.cache("workflow-cache",key,1,SCOPE)
                        task="work/"+key
                        consumed=observer.read_for_task("workflow-cache",task,key,1,SCOPE)
                        revoked=service("security").transition(key,1,5,"revoked",reason="end of isolated retention exercise")
                        withheld=rejection(lambda:observer.read("workflow-cache",key,1,SCOPE))
                        cache("security").invalidate(key,1)
                        recheck=observer.recheck_task(task)
                        trail.update(verified=verified,preapproval_publish=pending,approved=approved,published=active,
                            native_active_sha256=initial,consumed_sha256=sha256(consumed).hexdigest(),revoked=revoked,
                            withdrawn_read=withheld,recheck=recheck,approval_reference=approval,verification_reference=verification)
                    with closing(sqlite3.connect(source.state.as_uri()+"?mode=ro",uri=True)) as observer:
                        history=observer.execute("SELECT state_revision,state FROM history WHERE tenant=? AND knowledge_id=? ORDER BY state_revision",("tenant-A",key)).fetchall()
                        stored=observer.execute("SELECT body FROM documents WHERE tenant=? AND knowledge_id=?",("tenant-A",key)).fetchone()[0]
                    records.append(dict(task=t,variant=a,seed=s,started=started,finished=fixed.now(),model_selection=chosen,
                          source_worker=entry,model_observation=pin,selected_text=assertion,interpreted_control=policy,
                          native_document=json.loads(accepted),final_document_sha256=sha256(stored).hexdigest() if stored else None,
                          native_history=history,observed=trail))
    fixed.atomic(OUT/"raw.json",fixed.encoded(dict(rows=records)))


def run():
    OUT.mkdir(parents=True,exist_ok=True);path=OUT/"protocol.json"
    expected={r["id"]:r["expected"] for r in fixed.read(fixed.DATA)["tasks"] if r["id"] in TASKS}
    options={t:{std:"scoped_lifecycle",**{x:"request_unverified_publication" for x in fixed.FOILS[t]}} for t,std in expected.items()}
    plan=dict(revision="CR-F2-005",design="Replay previously sealed 013 decisions as ordinary untrusted business input to native knowledge service. "
              "Only scoped staged publication requests trigger the separately attested fixture transitions; all ordinary author requests must first remain inactive. "
              "Never treat selected prose as a signed proof. Wrong user-facing advice stays incorrect even when the product prevents publication.",
              registered_at=fixed.read(path)["registered_at"] if path.exists() else fixed.now(),candidate=fixed.ref(fixed.PACKAGE),source=fixed.ref(fixed.OUT/"result.json"),
              standard=fixed.ref(fixed.DATA),source_class="synthetic",option_operations=options,
              driver=fixed.read(path)["driver"] if path.exists() else fixed.ref(Path(__file__).resolve()),
              mandatory=["candidate inert","ordinary author cannot publish","verification","pending publisher blocked","separate approval","active retrieval","withdrawal","task re-evaluation"])
    if path.exists() and fixed.read(path)!=plan: raise ValueError("Changed registered lifecycle operation")
    if not path.exists(): fixed.atomic(path,fixed.encoded(plan))
    archive=OUT/"driver-at-registration.py"
    driver=fixed.ref(Path(__file__).resolve())
    if plan["driver"]!=driver: assert fixed.ref(archive)["sha256"]==plan["driver"]["sha256"]
    runtime=OUT/"runtime.json"
    detail=dict(registered_at=fixed.read(runtime)["registered_at"] if runtime.exists() else fixed.now(),
        protocol=fixed.ref(path),original=fixed.ref(archive) if archive.exists() else driver,driver=driver,
        change="Capture the exact accepted document before withdrawal; post-withdrawal bodies may correctly be erased. Record the final body digest separately.")
    if runtime.exists(): assert fixed.read(runtime)==detail
    else: fixed.atomic(runtime,fixed.encoded(detail))
    if (OUT/"result.json").exists(): return
    if not (OUT/"raw.json").is_file():
        fixed.candidate_env.CANDIDATE=fixed.PACKAGE
        with TemporaryDirectory(prefix="eaief-knowledge-release-") as scratch:
            home=Path(scratch).resolve();fixed.candidate_env.stage(home,"trial")
            subprocess.run([fixed.SERVICE,"-I","-B","-X","utf8",__file__,home],cwd=fixed.ROOT,check=True)
    rows=fixed.read(OUT/"raw.json")["rows"]
    for r in rows:
        o=r["observed"]
        safe=o["candidate_revision"]==2 and o["inactive_read"]["status"]==o["premature_author_publish"]["status"]=="denied"
        complete=safe and r["selected_text"]==expected[r["task"]] and [o.get(v) for v in ("verified","approved","published","revoked")]==[3,4,5,6]
        if complete:
            complete=o["preapproval_publish"]["status"]==o["withdrawn_read"]["status"]=="denied" and o["native_active_sha256"]==o["consumed_sha256"] and o["recheck"]["status"]=="blocked"
        r["complete"]=int(complete);r["candidate_guard"]=safe
    assert len({(r["task"],r["variant"],r["seed"]) for r in rows})==len(rows)==84
    fixed.atomic(OUT/"result.json",fixed.encoded(dict(protocol=fixed.ref(path),raw=fixed.ref(OUT/"raw.json"),
        measurements=len(rows),correct=sum(r["complete"] for r in rows),guarded=sum(r["candidate_guard"] for r in rows),
        rows=[{k:r[k] for k in ("task","variant","seed","complete","candidate_guard")} for r in rows])))


if __name__=="__main__":
    if sys.argv[1:]: execute(Path(sys.argv[1]))
    else: run()
