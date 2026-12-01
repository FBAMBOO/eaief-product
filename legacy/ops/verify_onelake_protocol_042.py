"""Read the independently downloaded transaction log and Parquet from the restarted data plane."""
from collections import defaultdict
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import ZipFile

import pyarrow.parquet as parquet

sys.path.insert(0,str(Path(__file__).resolve().parent))
from supply_onelake_protocol_042 import AREA
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def verify(attempt):
    out=AREA/attempt
    seal=ref(out/"end.json");batch=read(checked(seal));assert batch["code"]==0
    plan=read(checked(batch["registration"]))
    assert ref(Path(__file__).resolve())==plan["verifier"]
    for pin in [*plan["inputs"],*batch["raw"],plan["program"],plan["guest"],plan["jail"],plan["supply"],plan["prior"]]:checked(pin)
    report=read(out/"native.json")
    assert report["uid"]==61342 and len(report["route_table"].strip().splitlines())==1
    assert len(set(report["boot_pids"]))==2 and report["workspace"]!=report["lakehouse"]
    pins={r["path"].split("/receiver/tables/")[1]:r["sha256"] for r in plan["inputs"]}
    matched_keys=0;watermarks=set();restored=0;active=defaultdict(set)
    with ZipFile(out/"readback.zip") as z:
        assert len(z.namelist())==len(report["files"])==len(pins)==102 and set(z.namelist())==set(pins)
        for r in report["files"]:
            blob=z.read(r["name"])
            assert sha256(blob).hexdigest()==pins[r["name"]]==r["sha256"]==r["read_sha256"]
            assert r["length"]==r["read_bytes"]==len(blob) and r["read_status"]==200 and len(r["statuses"])==3
        for version in read(checked(plan["prior"]))["versions"]:
            g=version["group"]
            contents=z.read(version["transaction"]["path"].split("/receiver/tables/")[1])
            actions=[json.loads(line) for line in contents.splitlines()]
            commit,=[a["commitInfo"] for a in actions if "commitInfo" in a]
            for action in actions:
                if "remove" in action:active[g].remove(action["remove"]["path"])
                if "add" in action:active[g].add(action["add"]["path"])
            current,=active[g]
            assert g+"/"+current==version["parquet"]["path"].split("/receiver/tables/")[1]
            assert commit["release_version"]==version["label"] and commit["authorization_sha256"]==version["authorization_sha256"]
            physical=parquet.read_table(BytesIO(z.read(g+"/"+current))).to_pylist()
            assert sorted([r["month"],r["units"]] for r in physical)==version["values"]
            assert all(r["source_watermark"]==version["watermark"] for r in physical)
            matched_keys+=len(physical)
            if version["verb"]=="rollback":restored+=1
            elif version["sequence"]>1:watermarks.add(version["watermark"])
    assert len(active)==6 and matched_keys==132 and len(watermarks)==restored==30
    return immutable(out/"independent-review.json",dict(program=plan["verifier"],seal=seal,supply=plan["supply"],
        signed_source=plan["prior"],physical_files=102,parquet_and_log_bytes=sum(r["length"] for r in report["files"]),
        delta_versions=66,matched_key_values=matched_keys,distinct_changed_watermarks=len(watermarks),restores=restored,
        key_differences=0,scope="Six historical product-generated Delta tables, read after a true local Fabric-emulator service restart over the DFS protocol, authenticated by the separate local Entra emulator. A named Microsoft Fabric, Warehouse or SSRS hosted service was not used."))


if __name__=="__main__":print(verify(sys.argv[1]))
