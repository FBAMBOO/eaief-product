"""Reopen both recipient databases and compare observed 025/030 public-adapter behavior by key."""
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import sys
from xml.etree import ElementTree
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_engineering_compatibility_030 import BASE, ORIGINAL, OUT
from verify_system_root_causes_025 import immutable
from verify_system_reuse import checked, read, ref


def workbooks(folder):
    deliveries = {}
    with closing(sqlite3.connect((folder/"recipient.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone()==("ok",)
        for seq,version,image,digest,content in db.execute("select release_seq,version,image,content_sha256,workbook from report_delivery"):
            assert sha256(content).hexdigest()==digest and seq not in deliveries
            with ZipFile(BytesIO(content)) as book:
                sheet=ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
                cells={c.attrib["r"]:"".join(c.itertext()) for c in sheet.findall(".//{*}c")}
            assert cells["B4"]=="2026-10" and cells["B5"]=="2026-11"
            deliveries[seq]=(version,image,digest,cells)
    return deliveries


def verify():
    execution=OUT/"execution.json"
    end=read(execution)
    plan_file=checked(end["registration"])
    plan=read(plan_file)
    assert end["candidate"]==plan["candidate"]==ref(BASE/"release-030/candidate/EAIEF-REF.zip")
    assert end["exit"]==0 and plan["registered_at"]<=end["started_at"]<=end["ended_at"]
    assert checked(plan["original"])==ORIGINAL/"execution.json"
    assert checked(plan["model_inputs"]).read_bytes()==checked(plan["original_inputs"]).read_bytes()
    for item in [*end["files"],plan["driver"],plan["executor"],*plan["previous_failures"]]:
        checked(item)
    previous=ORIGINAL/"engine"
    current=plan_file.parent
    sources=[workbooks(folder) for folder in (previous,current)]
    assert sources[0].keys()==sources[1].keys()
    rows=[]
    for folder in (previous,current):
        rows.append([json.loads(line) for line in (folder/"cells.jsonl").read_bytes().splitlines()])
        assert read(folder/"builds.json")["candidate"]==ref(BASE/f"release-{'025' if folder==previous else '030'}/candidate/EAIEF-REF.zip")
    inputs=read(checked(plan["model_inputs"]))
    assert len(inputs)==len(rows[0])==len(rows[1])==84
    counts=defaultdict(Counter)
    for incoming,old,new in zip(inputs,*rows):
        assert all(old[k]==new[k]==v for k,v in incoming.items())
        assert old["route"]==new["route"]==plan["routes"][incoming["selected"]]
        assert end["started_at"]<=new["started"]<=new["finished"]<=end["ended_at"]
        def reasons(row):
            return [(r["entry"],r.get("check"),r.get("submitted"),r["reason"]) for r in row["refusals"]]
        assert reasons(new)==reasons(old)
        correct=new["route"]=="reviewed"
        for row,targets in zip((old,new),sources):
            assert [e["request"]["verb"] for e in row["effects"]]==(["deploy","rollback"] if correct else [])
            assert row["after"]["changes"]-row["before"]["changes"]==row["after"]["received"]-row["before"]["received"]==len(row["effects"])
            assert row["before"]["active"]==row["after"]["active"]
            for effect in row["effects"]:
                receipt=effect["receipt"]
                seq=receipt["release_seq"]
                assert targets[seq][:3]==(effect["request"]["watermark"],receipt["image"],receipt["sha256"])
                assert sources[0][seq][3]==sources[1][seq][3]
        counter=counts[incoming["task"]]
        counter.update(keys=1,correct_native_route=int(correct),deliveries=len(new["effects"]),refusals=len(new["refusals"]))
    assert set(counts)=={"T03","T-AC-10"} and all(v["keys"]==42 for v in counts.values())
    assert len(sources[1])==1+sum(v["deliveries"] for v in counts.values())
    for version in ("v1","v2"):
        assert read(previous/(version+"-daily.json"))==read(current/(version+"-daily.json"))
    return immutable(BASE/"remediation-030/review/legacy-engineering.json",dict(
        candidate=end["candidate"],previous=read(checked(plan["original"]))["candidate"],execution=ref(execution),
        program=ref(Path(__file__).resolve()),inputs=plan["model_inputs"],per_task=counts,recipient_workbooks=len(sources[1]),
        recipients=[ref(folder/"recipient.sqlite") for folder in (previous,current)],
        scope="Existing adapter calling convention using the original delivered 025 model proposals. Both native runs, retry counts and workbook cells were independently compared."))


if __name__=="__main__":
    print(verify())
