"""Check local report deliveries and host-adapter observations against the physical artifacts."""
from collections import Counter
from contextlib import closing
from datetime import datetime
import io
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT, read, ref, checked, digest, save


def reports(folder):
    marks, shipments, reversed_count = set(),0,0
    for group in sorted((folder/"native").glob("group-*")):
        events=read(group/"events.json")
        assert len(events["stages"])==6
        for stage in events["stages"][1:]:
            assert stage["commit"]<=stage["mirror_backup_finished"]<=stage["queryable"]
            marks.add(stage["watermark"])
        with ZipFile(group/"native.zip") as archive:
            assert archive.testzip() is None and len([k for k in archive.namelist() if k.startswith("replicas/round-")])==6
        file=group/"recipient.sqlite"
        with closing(sqlite3.connect(file.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            assert db.execute("pragma integrity_check").fetchone()==("ok",)
            boxes=list(db.execute("select release_seq,version,image,content_sha256,workbook from report_delivery order by release_seq"))
        assert len(boxes)==len(events["deliveries"])==11
        for (seq,ver,image,pin,blob),received in zip(boxes,events["deliveries"]):
            w=received["native"]
            assert digest(blob)==pin==w["sha256"] and len(blob)==w["bytes"]
            assert (seq,ver,image)==(w["seq"],w["watermark"],w["image"])
            with ZipFile(io.BytesIO(blob)) as book:
                assert digest(book.read("xl/worksheets/sheet1.xml"))==w["worksheet_sha256"]
            shipments+=1
            reversed_count+=received["verb"]=="rollback"
    assert (len(marks),shipments,reversed_count)==(30,66,30)
    compile=read(folder/"offline-fabric.json")
    assert all(x["returncode"]==0 and x["external_endpoint"] is None and x["adapter"]=="fabric" for x in compile.values())
    sql=(folder/"fabric-compiled.sql").read_text(encoding="utf8").lower()
    assert "select" in sql and "group by" in sql and "join" in sql
    return {"W08-T03":{"status":"PARTIAL","criteria":{"report_delivery":"30 distinct update watermarks; 66 delivered workbook bytes and worksheet hashes from 6 native receiver databases; 30 rollbacks.",
        "warehouse":"Local Fabric-adapter parse/compile passed; this run has no actual Fabric/OneLake managed deployment or SSRS service result."}}}


def hosts(folder):
    files=folder/"native";cells=read(files/"cells.json");checks=read(files/"checks.json");wire=read(files/"model-wire.json")
    assert len({(c["shape"],c["control"]) for c in cells})==len(cells)==12
    assert len(wire)==14 and all(w["observation"]["input_tokens"]==len(w["input_ids"]) and w["observation"]["output_tokens"]==6 for w in wire)
    assert len(checks)==355 and all(row["observed"]==row["expected"] and row["passed"] is True for row in checks)
    assert len({cell["source_receipt"] for cell in cells})==12 and all(cell["actual_model"]["classification"]=="actual" for cell in cells)
    req={"native":"12 transport/mode combinations; 12 distinct receiver receipts, 14 model token streams and 355/355 directly compared observations.",
         "external_compatibility":"Local endpoints exercised. The named ChatGPT MCP runtime and other claimed managed hosts require a corresponding isolated real platform test."}
    return {k:{"status":"PARTIAL","criteria":req} for k in ("W11-T03","TRIAL-I-MODEL")}


def verify(folder):
    register=ref(folder/"registration.json");execution=ref(folder/"end.json")
    p=read(checked(register));run=read(checked(execution))
    assert run["registration"]==register and datetime.fromisoformat(p["created_at"])<=datetime.fromisoformat(run["started_at"])<=datetime.fromisoformat(run["ended_at"])
    for v in p["inputs"].values():
        checked(v)
    edition=folder.parent.name
    nodes=reports(folder) if edition=="W08-T03" else hosts(folder)
    raw=[ref(f) for f in sorted(folder.rglob("*")) if f.is_file() and f.name not in ("end.json","registration.json")]
    inputs=p["inputs"]
    return save("platform-"+edition,dict(revision=p["revision"],candidate_sha256=p["baseline_sha256"],registration=register,execution=execution,
        recalculator=ref(Path(__file__).resolve()),nodes=nodes,run_binding=dict(candidate=inputs["candidate"],dataset=inputs["dataset"],
        runner=inputs["runner"],raw=raw,registered_at=p["created_at"],started_at=run["started_at"],ended_at=run["ended_at"],
        window_sources=[register,execution],isolation=p["isolation"],data_origin=p["data_origin"])))

if __name__=="__main__":
    print(verify(Path(sys.argv[1]).resolve()))
