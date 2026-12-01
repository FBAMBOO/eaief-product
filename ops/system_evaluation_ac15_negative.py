"""Exercise the AC-15 negative revision, scope and restored-projection predicates."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_case_cards as cards
OUT=cards.OUT/"W12-A15-N-016-r2"

def execute(home):
    sys.path[:0]=[str(home/"src"),str(home/"tests/knowledge")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from authority_fixture import NativeKnowledge,SCOPE
    from eaief.knowledge.invalidation import KnowledgeConsumers,initialize_projection
    inputs=home/".runtime/verified"
    tenant="tenant-A";key="daily-grain-guidance"
    with TemporaryDirectory(prefix="e3kn-") as tmp:
        root=Path(tmp).resolve();auth=NativeKnowledge(root,tenants=(tenant,))
        svc={role:auth.service(inputs,role,tenant) for role in ("author","verifier","business_approver","publisher","reader","security")}
        cache_path=root/"cache.sqlite";old=root/"old.sqlite"
        initialize_projection("cache",cache_path)
        consumer=KnowledgeConsumers(svc["reader"],{"cache":cache_path})
        with closing(sqlite3.connect(auth.auth)) as db,db:
            db.executescript((home/"src/eaief/knowledge/invalidation/retention.sql").read_text("utf8"))
        def history():
            with closing(sqlite3.connect(auth.state.as_uri()+"?mode=ro",uri=True)) as db:
                return [dict(revision=v,state_revision=s,state=st,actor=a,proof=json.loads(p) if p else None) for v,s,st,a,p in db.execute("select revision,state_revision,state,actor,proof from history where tenant=? and knowledge_id=? order by revision,state_revision",(tenant,key))]
        def epoch():
            with closing(sqlite3.connect(auth.state.as_uri()+"?mode=ro",uri=True)) as db:
                row=db.execute("select revision from epochs where tenant=?",(tenant,)).fetchone()
                return row[0] if row else 1
        events=[]
        def event(label,fn,want,role,revision,proof=None):
            prior=history();prior_epoch=epoch()
            try:
                answer=fn();result="allowed";error=None
                if isinstance(answer,bytes):answer=dict(sha256=sha256(answer).hexdigest(),bytes=len(answer))
            except (ValueError,PermissionError) as exc:answer=None;result="denied";error=str(exc)
            observed=history()
            events.append(dict(test=label,role=role,revision=revision,proof=proof,expected=want,actual=result,reason=error,
               reply=answer,before=prior,after=observed,prior_epoch=prior_epoch,after_epoch=epoch(),at=cards.now()))
        m1,b1,v1,a1=auth.content(tenant,key,1,text="Aggregate units separately before joining work to hours.")
        m2,b2,v2,a2=auth.content(tenant,key,2,text="Aggregate both units and hours by employee and date before joining.")
        def transition(r,ver,rev,dest,proof=None,reason=""):
            return lambda:svc[r].transition(key,ver,rev,dest,proof_ref=proof,reason=reason)
        event("submit-R1",lambda:svc["author"].feedback(m1,b1),"allowed","author",1)
        event("verify-R1",transition("verifier",1,2,"verified",v1),"allowed","verifier",1,v1)
        event("accept-R1",transition("business_approver",1,3,"accepted",a1),"allowed","business_approver",1,a1)
        event("publish-R1",transition("publisher",1,4,"active"),"allowed","publisher",1)
        event("cache-original-R1",lambda:consumer.cache("cache",key,1,SCOPE),"allowed","reader",1)
        with closing(sqlite3.connect(cache_path.as_uri()+"?mode=ro",uri=True)) as live,closing(sqlite3.connect(old)) as backup:
            live.backup(backup)
        event("submit-changed-R2",lambda:svc["author"].feedback(m2,b2),"allowed","author",2)
        event("author-premature-active",transition("author",2,2,"active"),"denied","author",2)
        event("verify-R2",transition("verifier",2,2,"verified",v2),"allowed","verifier",2,v2)
        event("use-R1-approval-on-R2",transition("business_approver",2,3,"accepted",a1),"denied","business_approver",2,a1)
        event("accept-correct-R2",transition("business_approver",2,3,"accepted",a2),"allowed","business_approver",2,a2)
        event("author-on-valid-publish-edge",transition("author",2,4,"active"),"denied","author",2)
        event("withdraw-R1",transition("security",1,5,"revoked",reason="Synthetic R1 withdrawal"),"allowed","security",1)
        event("publisher-with-prior-epoch-R2",transition("publisher",2,4,"active"),"denied","publisher",2)
        event("restore-original-live-projection",lambda:consumer.restore("cache",old),"allowed","reader",1)
        event("restored-reader-R1",lambda:consumer.read("cache",key,1,SCOPE),"denied","reader",1)
        event("never-active-R2",lambda:svc["reader"].read(key,2,SCOPE),"denied","reader",2)
        with closing(sqlite3.connect(cache_path.as_uri()+"?mode=ro",uri=True)) as db:
            after_cache=db.execute("select count(*) from projection where tenant=?",(tenant,)).fetchone()[0]
        with closing(sqlite3.connect(old.as_uri()+"?mode=ro",uri=True)) as db:
            before_cache=db.execute("select count(*) from projection where tenant=?",(tenant,)).fetchone()[0]
        checks=dict(events_match=all(e["actual"]==e["expected"] for e in events),
            denied_history_unchanged=all(e["before"]==e["after"] for e in events if e["expected"]=="denied"),
            exactly_one_initial_publish=[v["revision"] for v in history() if v["state"]=="active"]==[1],
            epoch_changed=events[11]["prior_epoch"]==1 and events[11]["after_epoch"]==2,
            old_epoch_refused=events[12]["actual"]=="denied" and "STALE_POLICY" in str(events[12]["reason"]),
            restore_filters_withdrawn=before_cache==1 and after_cache==0)
        cards.atomic(OUT/"raw.json",cards.encoded(dict(events=events,source_contents=[m1,m2],final_history=history(),cache_before=before_cache,cache_after=after_cache,checks=checks)))

def run():
    OUT.mkdir(exist_ok=True);path=OUT/"protocol.json"
    spec=next(t for t in json.loads(cards.CARDS.read_bytes())["tasks"] if t["id"]=="W12-A15")
    plan=dict(revision="CR-F2-005",registered_at=json.loads(path.read_bytes())["registered_at"] if path.exists() else cards.now(),candidate=cards.ref(cards.CANDIDATE),
        original=spec["system_cases"][1],standards=cards.ref(cards.CARDS),driver=cards.ref(Path(__file__).resolve()),isolated=True,data_origin="SYNTHETIC",
        sequence=["Publish R1 and retain projection backup","Submit distinct R2, reject author shortcut, verify R2","Reject R1 approval on R2","Accept genuine R2 approval; refuse author on eligible publisher edge",
                  "Withdraw R1 to advance the tenant epoch, deny genuine publisher using previously accepted R2","Restore R1 projection, compare native rows and check both versions inaccessible"],
        oracle="No extra active transition; every denied write preserves history; old epoch rejected; physical projection has one R1 before and zero after restore.")
    if path.exists():assert json.loads(path.read_bytes())==plan
    else:cards.atomic(path,cards.encoded(plan))
    if (OUT/"result.json").exists():return
    with TemporaryDirectory(prefix="e3ac15n-") as tmp:
        home=Path(tmp).resolve();cards.candidate_env.CANDIDATE=cards.CANDIDATE;cards.candidate_env.stage(home,"trial")
        start=cards.now();r=subprocess.run([cards.SERVICE,"-I","-B","-X","utf8",__file__,home],cwd=home,capture_output=True)
        cards.atomic(OUT/"execution.json",cards.encoded(dict(start=start,end=cards.now(),code=r.returncode,stderr=r.stderr.decode("utf8","replace"))))
        if r.returncode:raise RuntimeError(r.stderr.decode("utf8","replace")[-600:])
    raw=json.loads((OUT/"raw.json").read_bytes())
    cards.atomic(OUT/"result.json",cards.encoded(dict(protocol=cards.ref(path),execution=cards.ref(OUT/"execution.json"),raw=cards.ref(OUT/"raw.json"),checks=raw["checks"],passed=all(raw["checks"].values()))))
if __name__=="__main__":
    if len(sys.argv)==2:execute(Path(sys.argv[1]))
    else:run()
