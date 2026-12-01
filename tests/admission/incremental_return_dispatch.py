"""Test owner intake and frozen dispatch in a temporary project using only invented QA objects and identities."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime,timezone
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

root=Path(sys.argv[1]).resolve()
out=Path(sys.argv[2]).resolve()
sys.path.insert(0,str(root/"ops"))
import project_dispatch as p
import project_scope_registration as intake
import incremental_decisions as forms

api=p.frozen()[0]  # Read the signed planner, leaving original state untouched.
def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(p.formatted(value))
def read(path):return json.loads(path.read_bytes())
checks=[]
def ck(case,seen,required):
    checks.append(dict(case=case,actual=seen,expected=required,passed=seen==required))
def bad(fn):
    try:fn()
    except (ValueError,KeyError,TypeError,OSError):return True
    return False
t0="2026-01-01T12:00:00Z"; t1="2026-01-01T12:00:01Z";t2="2026-01-01T12:00:02Z";t3="2026-01-01T12:00:03Z"
with TemporaryDirectory(prefix="eaief-test-only-owner-inbox-") as temporary:
    p.ROOT=Path(temporary).resolve();p.CASE=p.ROOT/"evidence/admission/project-development";p.DEST=p.CASE/"dispatch"
    binding={"case_id":"QA-ONLY-NO-PROJECT-AUTHORITY","target_id":"synthetic/in-memory-target","target_version":"synthetic-version"}
    authority="FICTIONAL-QA-Owner"
    dag_hash=p.sha(b"fictitious unit test DAG")
    packet={"dag_sha256":dag_hash,"notice":"No actual candidate or actual customer approval in this fixture"}
    write(p.ROOT/forms.PACKET,packet);write(p.CASE/"owner-authority.json",{"attributed_to":authority})
    base={"dag_sha256":dag_hash,"binding":binding,"records":{}}
    nodes={};technical=[]
    for number in (1,2,3,4):
        tail=f"SCOPE-W99-T{number:02}"
        xid="X-"+tail;rid="R-"+tail;sid="S-"+tail;card=f"W99-T{number:02}"
        subject=f"fixture/{number}/subject.json"
        write(p.ROOT/subject,{"synthetic":True,"case":number,"tested":"One local test row only","remaining":"No deployed or real targets"})
        pin=p.sha((p.ROOT/subject).read_bytes())
        for id_,kind,dependencies,scope in [(xid,"experiment",[],None),(rid,"review",[xid],None),(sid,"signature",[rid],tail),(card,"implementation",[sid],None)]:
            nodes[id_]=dict(id=id_,kind=kind,level="G" if kind=="signature" else "F0",deps=dependencies,scope_id=scope,detail={"operation":f"Test-only local subject {number}"})
            if id_ not in (xid,rid):continue
            review=f"fixture/{number}/{id_}.json"
            write(p.ROOT/review,dict(node_id=id_,subject_path=subject,subject_sha256=pin,producer_id="QA-X" if id_==xid else "QA-R",
                reviewer_id="QA-R" if id_==xid else "QA-independent",status="ACCEPTED",reviewed_at=t0,tested="One local test row only",excluded="No deployed or real targets"))
            technical.append(dict(node=id_,subject=subject,review=review,upstream_subjects={v:pin for v in dependencies},scope_claims={},
                                  artifacts={n:p.sha((p.ROOT/n).read_bytes()) for n in (subject,review)}))
    write(p.DEST/"additions/first.json",{"binding":binding,"received_at":t0,"technical":technical})
    def sealed(name,data):
        f=p.DEST/name;f.parent.mkdir(parents=True,exist_ok=True)
        if f.exists():assert f.read_bytes()==data, name
        else:f.write_bytes(data)
        return {"path":name,"sha256":p.sha(data)}
    def project():
        with redirect_stdout(StringIO()):
            p.apply_additions(base,api,nodes,list(nodes),sealed,emit=True)
        pointer=read(p.DEST/"current.json")
        return read(p.DEST/pointer["registry"]["path"]),read(p.DEST/pointer["dispatch"]["path"])
    registry,report=project();catalog=forms.load_catalog(p.ROOT)
    ck("baseline reviewer fixture only", report["accepted_count"],8)
    ck("technical reviews alone open no implementation",report["ready_product_cards"],[])
    ck("four distinct fixture scopes",len(catalog["items"]),4)
    def response(decisions,at=t0):
        return {k:catalog[k] for k in ("packet_sha256","dag_sha256","binding","registry_sha256","candidate_packet","evidence_supplement")}|{
            "schema":forms.SCHEMA,"exported_at":at,"decisions":[dict(catalog["items"][idx],decision=state) for idx,state in decisions]}
    def submit(label,doc,*,signer=authority,reader="QA independent verifier",export=t1,review_at=t2,bad_rows=False):
        refs=[f"fixture-intake/{label}-{i}.json" for i in range(3)]
        data=p.formatted(doc)
        (p.ROOT/refs[0]).parent.mkdir(parents=True,exist_ok=True);(p.ROOT/refs[0]).write_bytes(data)
        source=dict(schema="eaief-owner-incremental-provenance-v1",binding=binding,response_sha256=p.sha(data),authority_id=signer,
                    source_reference="QA synthetic source record",statement="SIMULATION ONLY",role="fictional fixture owner",received_at=export)
        write(p.ROOT/refs[1],source)
        verdict=dict(schema="eaief-owner-incremental-review-v1",binding=binding,response_sha256=p.sha(data),provenance_sha256=p.sha((p.ROOT/refs[1]).read_bytes()),
                     producer_id="QA synthetic intake",reviewer_id=reader,reviewed_at=review_at,rows={} if bad_rows else {r["node_id"]:api["fingerprint"](r) for r in doc["decisions"]},
                     verdict="ACCEPTED")
        write(p.ROOT/refs[2],verdict)
        with intake.case_writer(p.DEST):return intake.load_owner_inputs(p,api,submit=refs)
    req=response([(0,"APPROVE"),(1,"DEFER"),(2,"RETURN"),(3,"REJECT")])
    def archive_count():return len(list((p.DEST/"owner-inputs").glob("*.json")))
    mutated=deepcopy(req);mutated["decisions"][0]["operation"]+=" plus additional work"
    for name,doc,kw in [
        ("wrong scope",mutated,{}),("wrong originating identity",req,{"signer":"QA wrong origin"}),
        ("self-reviewed provenance",req,{"reader":authority.swapcase()}),("receipt precedes export",req,{"export":"2025-12-31T23:00:00Z"}),
        ("review precedes receipt",req,{"review_at":"2025-12-31T23:02:00Z"}),("review omits row fingerprints",req,{"bad_rows":True})]:
        ck(name,[bad(lambda:submit(name.replace(" ","-"),doc,**kw)),archive_count()],[True,0])
    submit("batch",req)
    # Two non-approval rows remain eligible for a later explicit revision. A contradictory simultaneous row must not poison the archive.
    conflict=response([(1,"APPROVE")])
    ck("conflict rejected before append",[bad(lambda:submit("conflict",conflict)),archive_count()],[True,1])
    registry,report=project()
    approved=req["decisions"][0]["node_id"]
    ck("partial decision result",[report["accepted_count"],report["ready_product_cards"],archive_count()],[9,["W99-T01"],1])
    state=api["evaluate"](nodes,list(nodes),registry["records"],binding,p.DEST,datetime.now(timezone.utc))
    ck("formal and site gates unchanged",[report["site_release_authorizations"],report["stage_acceptances"]],[0,0])
    ck("three unapproved scopes keep authority gate",[state[r["node_id"]]["status"] for r in req["decisions"][1:]],["AWAIT_AUTHORITY"]*3)
    grant=next(iter(state[approved]["grants"].values()))
    ck("actual scope retained in generated grant",[grant["tested"],grant["limitations"],grant["adoption_operation"]],[req["decisions"][0][k] for k in ("tested","limitations","operation")])
    identical=read(p.DEST/"current.json");submit("renamed-replay",req)
    registry,report=project()
    ck("identical submission after approval", [archive_count(),read(p.DEST/"current.json")==identical],[1,True])
    submit("later-defer-to-approve",conflict,export=t2,review_at=t3)
    registry,report=project()
    ck("valid later decision releases only second fixture",[report["accepted_count"],report["ready_product_cards"],archive_count()],[10,["W99-T01","W99-T02"],2])
    prior=read(p.DEST/"current.json");project()
    ck("deterministic full rebuild",prior==read(p.DEST/"current.json"),True)
    # Alter a stored source only inside this discarded test project.
    f=next((p.DEST/"owner-inputs").glob("*.json"));original=f.read_bytes();broken=json.loads(original);broken["documents"][0]+=" ";write(f,broken)
    ck("mutated archived response rejected",bad(lambda:project()),True)
    f.write_bytes(original)
    registry,report=project()
    ck("restored immutable bytes rebuild original",prior==read(p.DEST/"current.json"),True)
    gate=Barrier(2)
    def race(choice):
        gate.wait(timeout=8)
        return bad(lambda:submit("race-"+choice,response([(2,choice)]),export="2026-01-01T12:00:04Z",review_at="2026-01-01T12:00:05Z"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        answers=list(pool.map(race,["REJECT","DEFER"]))
    registry,report=project()
    ck("two simultaneous independent writers only one appends",[sum(answers),archive_count(),report["ready_product_cards"]],[1,3,["W99-T01","W99-T02"]])
    finding="fixture/new-observation.json"
    write(p.ROOT/finding,dict(synthetic=True,reason="original technical result under independent re-examination"))
    candidate=req["decisions"][0]["subject_sha256"]
    write(p.DEST/"corrections/001.json",dict(schema="eaief-project-technical-withdrawal-v1",binding=binding,reviewer_id="QA new reviewer",
          reason="test-only withdrawal of an upstream result",observed_at="2026-01-01T12:01:00Z",evidence={"path":finding,"sha256":p.sha((p.ROOT/finding).read_bytes())},affected={"X-"+approved[2:]:candidate}))
    registry,report=project()
    new_state=api["evaluate"](nodes,list(nodes),registry["records"],binding,p.DEST,datetime.now(timezone.utc))
    ck("prior owner response cannot promote withdrawn source",[new_state[approved]["status"],new_state["W99-T01"]["status"],report["ready_product_cards"],
                                                               report["site_release_authorizations"],report["stage_acceptances"]],["BLOCKED","BLOCKED",["W99-T02"],0,0])

out.parent.mkdir(parents=True,exist_ok=True)
fail=[r["case"] for r in checks if not r["passed"]]
out.write_text(json.dumps(dict(scope="Fictional QA case W99 only in TemporaryDirectory; production files and owner responses were never used as hypothetical decisions.",
   executed_at=datetime.now(timezone.utc).isoformat(),program_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
   component_hashes={n:sha256((root/"ops"/n).read_bytes()).hexdigest() for n in ("project_dispatch.py","project_scope_registration.py","incremental_decisions.py")},
   observations=checks,checks=len(checks),failures=fail),indent=2)+"\n",encoding="utf8")
print(len(checks),fail)
raise SystemExit(bool(fail))

