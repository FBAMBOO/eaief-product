"""Independent knowledge lifecycle audit, seven held-out pre-withdrawal states plus actual native source controls."""
import sys,zipfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_system_knowledge_018 as knowledge
from verify_system_acceptance_common import ROOT,OUT,read,ref,checked,save,classify
from verify_system_reuse import digest

def verify():
    earlier=knowledge.verify();previous=read(checked(earlier))
    d=OUT.parent/"release-018/cards/run-001/knowledge-withdrawal";end=ref(d/"end.json");e=read(checked(end));reg=e["registration"];p=read(checked(reg))
    assert e["registration"]==reg and p["candidate"]==previous["run_binding"]["candidate"]
    for num in ["15","16"]:
        assert all(previous["nodes"]["SYS-T-AC"+num+"-"+c]["status"]=="PASS" for c in "PNR")
    log=ref(d/"native.json");cases=read(checked(log))
    assert set(cases)=={"raw","candidate","verified","accepted","active","superseded","quarantined"}
    for name,r in cases.items():
        assert r["raw_provisioned"]==(name=="raw") and r["remaining"]==r["restored"]==0 and r["refusal"]
        before=r["history_before"];after=r["history_after"]
        assert after[:-1]==before and before[-1][1]==name and after[-1]==[len(after),"revoked","security"]
        assert [a[0] for a in after]==list(range(1,len(after)+1))
        if name in ("active","superseded"):
            assert before[:5]==[[1,"raw","author"],[2,"candidate","author"],[3,"verified","verifier"],[4,"accepted","business_approver"],[5,"active","publisher"]]
    names=["src/eaief/knowledge/__init__.py","src/eaief/knowledge/invalidation/__init__.py"]
    with zipfile.ZipFile(checked(p["candidate"])) as z: core,restore=[z.read(n) for n in names]
    assert b".verify(signature,raw)" in core and b'app.validation_ref==val_ref' in core and b'val.signer!=chain["author"]' in core and b"proof[" in core and b'doc.content_revision' in core
    assert b'self.knowledge.read(key,rev,json.loads(scope))==body' in restore and b"if scope in scopes and eligible(key,rev,scope,body)" in restore
    finding="Seven start states each appended one authorized terminal revocation preserving full prior history. Cold restoration yielded zero revived rows in all seven. Six states came through normal transitions and raw came from a versioned historical fixture. Same-build AC15/16 independently validated separate principals, content-bound signatures, purpose, epoch, disclosures, restore and consumer withdrawal. Source review confirms re-verification and live eligibility during restore."
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    classify(nodes,graph,"W12-F07","PASS",finding,log)
    return save("finding-F07-018",dict(revision=p["revision"],candidate_sha256=previous["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,components=dict(zip(names,map(digest,[core,restore]))),
        run_binding=dict(candidate=p["candidate"],dataset=read(checked(p["groups"]["knowledge-withdrawal"]))["dataset"],runner=p["driver"],raw=e["raw"]+[earlier]+previous["run_binding"]["raw"],registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation="018 native knowledge service and source/backup fixtures.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
