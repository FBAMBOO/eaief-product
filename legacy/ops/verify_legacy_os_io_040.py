"""Independently check lawful preview I/O, watched directories and origins of loaded product code."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,ROOT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-040/legacy-os-audit"


def snapshot(proof):
    with closing(sqlite3.connect(checked(proof).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        names=[n for n, in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        assert all(n.replace("_","").isalpha() for n in names)
        return {n:db.execute('SELECT * FROM "'+n+'" ORDER BY rowid').fetchall() for n in names}


def verify():
    ep=ref(AREA/"end.json");run=read(checked(ep));reg=read(checked(run["registration"]))
    assert reg["verifier"]==ref(Path(__file__).resolve()) and reg["driver"]!=reg["verifier"]
    checked(reg["driver"]);prior=read(checked(reg["prior"]));old=read(checked(reg["old_execution"]))
    assert reg["candidate"]==prior["candidate"]==old["candidate"] and reg["dataset"]==old["stages"][1]["database"]
    assert prior["read_only_original_subscope"]=="PASS" and reg["directory_filter"]==31
    fixture=snapshot(reg["dataset"]);source,restored=[snapshot(s["database"]) for s in run["cases"]]
    assert source==restored and set(source)==set(fixture) and len(source)==10
    assert source["migration_event"]==fixture["migration_event"]==[]
    for n in fixture.keys()-{"session_binding","resource_grant","ref_reader"}:assert source[n]==fixture[n]
    assert source["session_binding"][:-1]==fixture["session_binding"] and len(source["session_binding"])==len(fixture["session_binding"])+1
    for n in ("resource_grant","ref_reader"):
        assert [row[:-1] for row in source[n]]==[row[:-1] for row in fixture[n]]
    cal=run["calibration"];assert cal["initial"]==258 and cal["after_create_read_remove"]==0
    assert cal["c1"]["write_ops"]>cal["c0"]["write_ops"] and cal["c1"]["write_bytes"]-cal["c0"]["write_bytes"]>=cal["size"]
    assert cal["c2"]["read_ops"]>cal["c1"]["read_ops"] and cal["c2"]["read_bytes"]-cal["c1"]["read_bytes"]>=cal["size"]
    original=read(checked(reg["proposal"]))["input"];assert original["id"]==reg["object_id"] and original["schema_version"]=="1.0"
    rows=[];pids=set();files=[];binaries=[]
    with ZipFile(checked(reg["candidate"])) as z:
        for stage,earlier in zip(run["cases"],old["stages"],strict=True):
            item=read(checked(stage["observed"]));archived=read(checked(earlier["response"]))
            assert item["registration_sha256"]==run["registration"]["sha256"] and item["db_sha256"]==stage["before"]==stage["after"]==stage["database"]["sha256"]
            assert stage["final_names"]==["registry.sqlite"] and stage["initial"]==258
            assert item["pid"] not in pids
            pids.add(item["pid"])
            assert [e["operation"] for e in item["operations"]]==["read","preview"]
            assert [e["output"] for e in item["operations"]]==[archived["source"],archived["preview"]]
            assert archived["source"]==original and archived["preview"]["after"]==dict(original,schema_version="2.0",revision=original["revision"]+1)
            for event in item["operations"]:
                assert reg["registered_at"]<=run["started"]<=stage["watch_started"]<=event["started"]<=event["ended"]<=stage["watch_ended"]<=run["ended"]
                a,b=event["before"],event["after"]
                assert set(a)==set(b)=={"read_ops","write_ops","other_ops","read_bytes","write_bytes","other_bytes"}
                delta={n:b[n]-a[n] for n in a};assert min(delta.values())>=0
                rows.append(dict(stage=stage["index"],pid=item["pid"],operation=event["operation"],io=delta,
                                 directory_write_signal=stage["after_worker"]==0,raw=stage["observed"]))
            for path,h in item["package_modules"].items():assert path.startswith("src/eaief/") and sha256(z.read(path)).hexdigest()==h
            assert "src/eaief/registry/__init__.py" in item["package_modules"]
            for path,h in item["read_contracts"].items():assert path.startswith(".runtime/verified/F11/contracts/") and ref(ROOT/path)["sha256"]==h
            assert item["read_contracts"] and item["loaded_runtime"]
            for name,f in item["loaded_runtime"].items():
                path=Path(f["path"]);assert path.name.lower()==name and sha256(path.read_bytes()).hexdigest()==f["sha256"]
            files.append(dict(product=item["package_modules"],contracts=item["read_contracts"]))
            binaries.append(item["loaded_runtime"])
    assert files[0]==files[1] and binaries[0]==binaries[1]
    observed=all(r["io"]["read_ops"]>0 and r["io"]["read_bytes"]>0 and r["io"]["write_ops"]==r["io"]["write_bytes"]==0 and not r["directory_write_signal"] for r in rows)
    return immutable(AREA/"independent-review.json",dict(registration=run["registration"],raw=ep,verifier=reg["verifier"],
        candidate=reg["candidate"],previous_sqlite_review=reg["prior"],cases=rows,program_and_source_inventory=files[0],
        native_images=binaries[0],positive_calibration=cal,ordinary_read_only_os_witness="PASS" if observed else "REVIEW",
        complete_original_case="PARTIAL",complete_W12_A02="PARTIAL",
        scope="Window-local Windows process I/O and source-directory change notification for legitimate read and preview. The process counters aggregate all descriptors. The watcher covers names, attributes, size and last write of directory contents; storage caches affect notification timing. Neither this observation nor restored-state equality qualifies specialist negative branches."))


if __name__=="__main__":print(verify())
