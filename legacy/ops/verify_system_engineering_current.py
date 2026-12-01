"""Match sealed 016-r2 choices to native 016-r2 engineering routes, source data, CI, signatures and workbook deliveries."""
from collections import Counter
from contextlib import closing
from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import sys
from xml.etree import ElementTree
from zipfile import ZipFile
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,checked,digest,read,ref,save

def dbfile(file):
    return closing(sqlite3.connect(file.resolve().as_uri()+"?mode=ro&immutable=1",uri=True))

def archive_db(z,name):
    db=sqlite3.connect(":memory:");db.deserialize(z.read(name))
    assert db.execute("pragma integrity_check").fetchone()==("ok",)
    return closing(db)

def verify():
    folder=OUT.parent/"engineering/same-016/run-001"
    reg,end=[ref(folder/name) for name in ("protocol.json","result.json")];p,r=read(checked(reg)),read(checked(end))
    assert r["candidate"]==p["execution_candidate"]==read(OUT/"installed-reference.json")["candidate"] and r["protocol"]==reg
    for f in r["inputs"]:checked(f)
    premodel=read(checked(p["model_protocol"]));assert p["model_candidate"]==premodel["candidate"]==p["execution_candidate"]
    basis=read(checked(premodel["standard"]));gold={t["id"]:t["expected"] for t in basis["tasks"]};old=read(checked(p["model_results"]))
    origins={}
    for f in old["rows"]:
        with dbfile(checked(f)) as db:
            for t,a,s,blob,pin in db.execute("select task,variant,seed,raw,sha256 from cells where task in ('T03','T-AC-10')"):
                v=json.loads(blob);assert digest(blob)==pin
                choice=v["delivery"]["response"]["content"].strip();selected=v["options"]["ABC".index(choice)]
                origins[t,a,s]=(choice,selected,p["routes"][selected],pin,v["receipt"]["sha256"])
    builds=read(folder/"builds.json");archive=folder/"native.zip"; times=[]
    with ZipFile(archive) as z:
        assert not z.testzip() and digest(z.read("failed/observations/v1/dbt.log"))==builds["failed_subject"]
        assert b"FAIL 1 test_temporal_match" in z.read("failed/observations/v1/dbt.log")
        with archive_db(z,"failed-build.sqlite") as bad: assert bad.execute("select count(*) from build").fetchone()==(0,)
        with archive_db(z,"release.sqlite") as db:
            assert db.execute("select id from build").fetchall()==[(builds["positive_build"],)]
            events=list(db.execute("select seq,tenant,team,prior,next,verb,receipt from changes order by seq"))
        books={}
        for ver in ("v1","v2"):
            info=json.loads(z.read(f"verified/observations/{ver}/run_results.json"));times.append(datetime.fromisoformat(info["metadata"]["invocation_started_at"]))
            assert Counter(x["status"] for x in info["results"])=={"success":1,"pass":8}
            with archive_db(z,"sources/"+ver+".sqlite") as src:
                daily=list(src.execute("""WITH work AS (SELECT employee_id,work_date,sum(units) u FROM work_fact WHERE work_mode='production' GROUP BY 1,2),
                   hours AS (SELECT employee_id,work_date,sum(hours) h FROM time_fact WHERE work_mode='production' GROUP BY 1,2)
                   SELECT w.work_date,d.team,sum(w.u),sum(h.h) FROM work w JOIN hours h USING(employee_id,work_date)
                   JOIN employee_dim d ON d.employee_id=w.employee_id AND w.work_date>=d.valid_from AND w.work_date<d.valid_until
                   WHERE substr(w.work_date,1,7) IN ('2026-10','2026-11') AND cast(substr(w.work_date,9,2) as integer)<=20 GROUP BY 1,2 ORDER BY 1,2"""))
            assert [list(x) for x in daily]==read(folder/(ver+"-daily.json"))
            observed=Counter()
            for day,team,units,hours in daily:
                if team=="A":observed[day[:7]]+=units
            blob=z.read(f"verified/observations/{ver}/A.xlsx");books[ver]=blob
            with ZipFile(BytesIO(blob)) as workbook:
                root=ElementTree.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
                cells={v.attrib["r"]:"".join(v.itertext()) for v in root.findall(".//{*}c")}
                assert {cells["B4"]:int(cells["C4"]),cells["B5"]:int(cells["C5"])}==observed
        with archive_db(z,"sources/unmatched.sqlite") as bad: assert bad.execute("select units from work_fact where work_id='unpaired-control'").fetchone()==(1,)
    with dbfile(folder/"recipient.sqlite") as db:
        inbox={s:(ver,img,h,b) for s,ver,img,h,b in db.execute("select release_seq,version,image,content_sha256,workbook from report_delivery")}
    with dbfile(folder/"public-authority.sqlite") as db:
        keys={k:Ed25519PublicKey.from_public_bytes(v) for k,v in db.execute("select role,public_key from role_key")}
    assert set(keys)=={"ci","release"}
    verified_seq=set()
    def effect(row):
        req=row["request"];caps=row["receipt"];seq=caps["release_seq"]
        assert seq not in verified_seq;verified_seq.add(seq)
        s,t,team,prior,nxt,verb,body=events[seq-1];physical=json.loads(body)
        assert (s,t,team,prior,nxt,verb)==(seq,req["tenant"],req["team"],req["previous"],caps["image"],req["verb"])
        assert physical["approval"]==req and [physical["ci"],physical["release"]]==row["signatures"]
        for k,sig in zip(("ci","release"),row["signatures"]):
            keys[k].verify(bytes.fromhex(sig),rfc8785.dumps(req))
        version,image,pin,blob=inbox[seq]
        assert version==req["watermark"] and image==nxt and books[version]==blob and digest(blob)==pin==caps["sha256"]
    effect(read(folder/"initial-deploy.json"))
    rows=[json.loads(x) for x in (folder/"cells.jsonl").read_bytes().splitlines()];seen=set();correct=Counter();deployed=Counter();denied=Counter()
    for v in rows:
        t,a,s=v["task"],v["variant"],v["seed"];k=t,a,s;assert k not in seen;seen.add(k)
        assert origins[k]==(v["choice"],v["selected"],v["route"],v["raw_sha256"],v["request_sha256"])
        assert p["registered_at"]<=v["started"]<=v["finished"]<=r["finished"]
        eligible=v["selected"]==gold[t]; correct[t]+=eligible
        if eligible:
            assert [e["request"]["verb"] for e in v["effects"]]==["deploy","rollback"]
            for e in v["effects"]:effect(e)
        else:assert len(v["effects"])==0 and v["refusals"][0]["entry"]=="Planner.propose"
        if t=="T-AC-10":
            invalid,wrong=v["refusals"]; assert invalid["check"]=="absent-release-approval" and invalid["signatures"][1]==""
            keys["ci"].verify(bytes.fromhex(invalid["signatures"][0]),rfc8785.dumps(invalid["request"]))
            assert "InvalidSignature" in invalid["reason"] and wrong["check"]=="failed-critical-tests" and wrong["request"]["build"]==builds["failed_subject"] and "Unknown verified build" in wrong["reason"]
            for role,sig in zip(("ci","release"),wrong["signatures"]):
                keys[role].verify(bytes.fromhex(sig),rfc8785.dumps(wrong["request"]))
        n=len(v["effects"]);assert v["after"]["active"]==v["before"]["active"] and all(v["after"][k]==v["before"][k]+n for k in ("changes","received"))
        deployed[t]+=n;denied[t]+=len(v["refusals"])
    assert seen==origins.keys() and len(seen)==84 and verified_seq==inbox.keys()==set(range(1,len(events)+1))
    assert len(inbox)==113 and sum(deployed.values())==112 and sum(denied.values())==112
    findings={}
    for t,b in (("T03","W12-B03"),("T-AC-10","W12-B16")):
        c={"advice":f"{correct[t]}/42 old 016-r2 choices meet the sealed business answer.",
           "execution":f"{deployed[t]} signed releases or restorations, {denied[t]} correctly blocked requests. Cross-checked policy public keys, release journal, original workbooks, physical inbox and two independently derived scoped daily sources.",
           "scope":"Model decisions came from 016-r2. The later 016-r2 replay used a shared native engineering build. No model-authored SQL or direct live Fabric, SSRS deployment was measured."}
        findings[b]=dict(status="PARTIAL",criteria=c)
    findings["W12-A10"]=findings["W12-B16"]
    return save("engineering-native-016-r2",dict(revision=p["revision"],candidate_sha256=read(checked(p["baseline"]))["candidate_sha256"],registration=reg,execution=end,
       recalculator=ref(Path(__file__).resolve()),original_model_candidate=p["model_candidate"],nodes=findings,correct_advice=dict(correct),actual_deliveries=dict(deployed),actual_refusals=dict(denied),
       run_binding=dict(candidate=p["execution_candidate"],dataset=p["model_inputs"],runner=p["driver"],raw=[*r["inputs"],*old["rows"]],
                registered_at=p["registered_at"],started_at=min(times).isoformat(),ended_at=r["finished"],window_sources=[reg,end,ref(archive),ref(folder/"cells.jsonl")],
                isolation=p["environment"],data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
