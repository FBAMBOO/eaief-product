"""Verify both complete ZIP inventories and report the per-member change boundary for 018."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_impact import inventory
from system_source_acceptance import BASE,now,ref,save
from system_trace_release import PREVIOUS,paths


def run():
    directory,current=paths("018")
    groups={
        "CASE01":["integrations/20261130/analysis-cases/","src/eaief/audit/","src/eaief/context/","src/eaief/relations/","src/eaief/gates/"],
        "CASE02":["integrations/20261130/analysis-cases/","src/eaief/context/","src/eaief/relations/","src/eaief/gates/"],
        "A03":["src/eaief/relations/","src/eaief/catalog/"],
        "A04/A05/A06/A08":["src/eaief/context/","src/eaief/gates/","src/eaief/relations/"],
        "A17":["src/eaief/audit/","integrations/20261130/analysis-cases/"],
        "U04":["integrations/20261130/context-inspector/","src/eaief/context/","src/eaief/gates/","src/eaief/relations/"],
        "deployment manager lifecycle/load/recovery":["ops/deploy/"],
        "source adapter and ordered checkpoint":["adapters/source/","src/eaief/registry/","src/eaief/catalog/"],
        "engineering compiler and physical receiver":["adapters/engineering/","adapters/analytics/"],
        "engineering end-to-end gate":["src/eaief/gates/","src/eaief/planning/","adapters/engineering/"],
        "quantity parsing and live gate":["src/eaief/context/","src/eaief/gates/","src/eaief/catalog/"],
    }
    old,new=(inventory(p) for p in (PREVIOUS,current))
    for pkg,index in ((PREVIOUS,old),(current,new)):
        with ZipFile(pkg) as z:index["inventory.json"]=sha256(z.read("inventory.json")).hexdigest()
    rows=[]
    for name in sorted(old.keys()|new.keys()):
        a,b=old.get(name),new.get(name)
        status="added" if a is None else "removed" if b is None else "equal" if a==b else "changed"
        rows.append(dict(path=name,before=a,after=b,status=status))
    assessment={}
    for label,prefixes in groups.items():
        subset=[row for row in rows if row["path"].startswith(tuple(prefixes))]
        assert subset
        diff=[row["path"] for row in subset if row["status"]!="equal"]
        assessment[label]=dict(prefixes=prefixes,members=len(subset),changed=diff,assessment=
            "Re-execute or explicitly assess changed paths and their transitive callers" if diff else
            "Named member bytes match; historical runs apply to their measured module, inputs and environment only")
    save(directory/"impact.json",dict(revision="CR-F2-005",at=now(),before=ref(PREVIOUS),after=ref(current),
        program=ref(Path(__file__).resolve()),counts=dict(Counter(r["status"] for r in rows)),members=rows,
        components=assessment,scope="Complete ZIP inventory, including the inventory envelope itself. Component labels declare scope; raw exact digests support narrower transfer. Matching code alone does not redate a past run or establish a new integrated acceptance."))
if __name__=="__main__":run()

