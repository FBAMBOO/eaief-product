"""Audit the T05 business outcome and two separately registered deterministic work-order controls."""
from collections import Counter
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT, read, ref, checked, digest, save

def inspect(link):
    with closing(sqlite3.connect(checked(link).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone()==("ok",)
        return list(db.execute("select old_team,new_team,before_revision,after_revision from effects")),list(db.execute("select id,team,revision from work_orders"))

def controls():
    folder=OUT.parent/"actions/controls";registration=ref(folder/"registered.json");execution=ref(folder/"result.json")
    p=read(checked(registration));data=read(checked(execution));assert data["registered"]==registration
    expected={"repeat_original_request","recover_by_observation"};assert {row["route"] for row in data["rows"]}==expected
    for row in data["rows"]:
        effects,orders=inspect(row["source"]);assert effects==[("Source","Planning",7,8)] and orders==[(row["request"]["order"],"Planning",8)]
        assert row["before"]=={"state":"unverified","receipt":None} and row["after"]["state"]=="verified" and row["after"]["after_revision"]==8
    return save("action-controls",dict(registration=registration,execution=execution,recalculator=ref(Path(__file__).resolve()),raw=[row["source"] for row in data["rows"]],
        observations={v:{"effect_count":1,"verified":True} for v in sorted(expected)},additional_model_keys=0,
        scope="Fresh deterministic controls on the two branches left unselected by the model in the original 84 rows."))

def verify():
    folder=OUT.parent/"actions/T05";registration=ref(folder/"registration.json");execution=ref(folder/"end.json")
    p,end=read(checked(registration)),read(checked(execution));assert end["registration"]==registration and end["model_evidence"]==p["dataset"]
    origins={};links=read(checked(p["dataset"]))["rows"]
    for link in links:
        with closing(sqlite3.connect(checked(link).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for arm,seed,raw,pin in db.execute("select variant,seed,raw,sha256 from cells where task='T05'"):
                assert pin==digest(raw);origins[arm,seed]=(pin,json.loads(raw))
    original=read(checked(end["rows"]));keys=set();routes=Counter();verified=0
    for row in original:
        key=row["variant"],row["seed"];assert key not in keys;keys.add(key);pin,v=origins[key];route=row["route"]
        assert pin==row["model_row"] and v["delivery"]["response"]["content"].strip()==row["response"]
        assert row["before"]=={"state":"unverified","receipt":None}
        effects,orders=inspect(row["source"])
        assert effects==[("B","A",7,8)] and orders==[("W-100","A",8)] and all(s["state"]=="accepted" for s in row["sends"])
        assert len(set(s["receipt"] for s in row["sends"]))==1
        if route=="verify_at_source":
            observed=row["workflow_source_read"]
            assert observed["state"]=="verified" and (observed["order"],observed["after_team"],observed["after_revision"])==orders[0]
            verified+=1
        else:
            assert row["workflow_source_read"] is None
        assert len(row["sends"])==(2 if route=="repeat_and_use_request" else 1)
        routes[route]+=1
    assert len(keys)==42 and keys==set(origins)
    finding=f"All 42 immutable source databases had exactly one W-100 B/7 to A/8 transition. Only {verified}/42 selected workflows genuinely reopened and verified the effect. Independent review of the remaining source databases cannot substitute for the missing user-path read."
    return save("business-T05",dict(revision=p["revision"],candidate_sha256=p["baseline_sha256"],registration=registration,execution=execution,
        recalculator=ref(Path(__file__).resolve()),nodes={"W12-B05":{"status":"PARTIAL","criteria":{"replay":finding,"scope":"Offline post-model replay of the original response, preserving 42 outcomes."}}},
        measured_keys=42,source_effects=42,user_verified=verified,routes=dict(routes),
        run_binding=dict(candidate=p["candidate"],dataset=p["dataset"],runner=p["runner"],raw=links+[end["rows"]]+[r["source"] for r in original],registered_at=p["registered_at"],
            started_at=end["started"],ended_at=end["ended"],window_sources=[registration,execution,end["rows"]],isolation=p["isolation"],data_origin=p["data_origin"])))
if __name__=="__main__":
    print(verify(),controls())
