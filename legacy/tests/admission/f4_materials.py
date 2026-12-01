"""Exercise F4 material intake with a disposable inbox and the real frozen definitions."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops"))
import f4_materials as intake
from check_confirmation import validate as check_legacy
from incremental_decisions import load_catalog


def encoded(data):
    return (json.dumps(data,ensure_ascii=False,indent=2)+"\r\n").encode("utf-8-sig")


def controls():
    area = ROOT/"evidence/admission/project-development/dispatch"
    pointer = json.loads((area/"current.json").read_bytes())
    paths = [area/"current.json"]+[area/ref["path"] for ref in pointer.values() if isinstance(ref,dict) and "path" in ref]
    paths += [ROOT/"evidence/dispatch"/p for p in ("events.jsonl","tasks.tsv","snapshot.json")]
    paths += [ROOT/"evidence/admission/requests.json"]
    return {p.relative_to(ROOT).as_posix():intake.hashfile(p) for p in paths}


def run():
    results = []
    def check(name, condition):
        if not condition:
            raise AssertionError(name)
        results.append(name)

    def rejected(name, fn, message=""):
        try:
            fn()
        except (ValueError, OSError) as exc:
            check(name,message in str(exc))
        else:
            raise AssertionError(name+" was accepted")

    before = controls()
    catalog = intake.catalog()
    rows = {row["node_id"]:row for row in catalog["items"]}
    with ZipFile(ROOT.parent/"EAIEF_product-development-specification_F2-E3_G1-r1_zh.zip") as frozen:
        dag = frozen.read(next(n for n in frozen.namelist() if n.endswith("/dispatch/dag.json")))
        nodes = {r["id"]:r for r in json.loads(dag)["nodes"] if r["level"]=="F4_TEST_PERMISSION" and r["kind"]=="signature"}
        cards = json.loads(frozen.read(next(n for n in frozen.namelist() if n.endswith("/tasks/session_cards.json"))))["tasks"]
    cards = {card["id"]:card for card in cards}
    check("frozen DAG bytes and all 83 permit definitions",sha256(dag).hexdigest()==catalog["dag_sha256"] and set(nodes)==set(rows) and len(nodes)==83)
    for nid,node in nodes.items():
        row = rows[nid]
        card = cards[node["detail"]["card"]]
        check(nid+" signed card, role, predicate, dependency, evidence",
              (row["scope_id"],row["operation"],row["required_role"],row["predicates"],row["dependencies"],row["independent_role"],row["evidence_required"])
              ==(card["scope_requirements"]["additional_subject_id"],card["scope_requirements"]["exact_operation"],node["role"],
                 node["detail"]["predicates"],node["deps"],card["review"]["reviewer"],card["review"]["evidence"]))
    matrix = {f"S-SCOPE-W12-{group}{i:02}" for group,total in (("A",18),("B",24),("F",32)) for i in range(1,total+1)}
    matrix.update(f"S-SCOPE-W12-T{i:02}" for i in range(5,11))
    direct = {k for k,r in rows.items() if r["dependencies"]==["W12-T02"]}
    check("80 individual cases and two matrix/review objects",len(matrix)==80 and direct==matrix|{"S-SCOPE-W12-T04","S-SCOPE-W12-T11"})
    hold = "S-SCOPE-W12-H01"
    check("enterprise holdout needs two concrete I entries",set(rows[hold]["enterprise_dependencies"])=={"ENTRY-I-EVALUATION","ENTRY-I-MODEL"})
    old_file = next((ROOT/"evidence/admission/returns").glob("*/response.json"))
    old = check_legacy(old_file)
    old_ids = {r["item_id"] for r in old["answers"]}
    recent = {r["node_id"] for r in load_catalog()["items"]}
    check("original 56 answers including eight enterprise entries",len(old_ids)==56 and sum(k.startswith("ENTRY-I-") for k in old_ids)==8)
    check("different object sets for original, development and F4",not (old_ids & nodes.keys() or recent & nodes.keys() or old_ids & recent))
    def entry(key, material):
        return {**{k:rows[key][k] for k in ("node_id","scope_id","definition_sha256")},"material":material}
    first,second = "S-SCOPE-W12-A01","S-SCOPE-W12-A02"
    doc = dict(schema=intake.SCHEMA,dag_sha256=catalog["dag_sha256"],packet_sha256=catalog["packet_sha256"],
               exported_at="2026-11-25T08:00:00Z",effectiveness="MATERIALS_ONLY",
               entries=[entry(first,{"status":"PENDING"}),entry(second,{"target_mode":"ISOLATED","version":"qa-build","oracle_ref":"offline-oracle/example"})])
    raw = encoded(doc)
    check("sparse isolated and pending fields accepted without site or case",len(intake.validate(raw,catalog)["items"])==2)
    check("enterprise unfinished facts accepted as reported",len(intake.validate(encoded({**doc,"entries":[entry(first,{"target_mode":"ENTERPRISE",
          "needed":"The site manager will be confirmed","evidence_ref":"unopened/controlled-index"})]}),catalog)["items"])==1)
    check("old frozen materials remain receivable as observations",not intake.validate(encoded({**doc,"entries":[entry(hold,{"needed":"Not eligible"})]}),catalog)["authority_verified"])
    rejected("old 56 routes to original validator",lambda:intake.validate(old_file.read_bytes(),catalog),"check_confirmation")
    rejected("incremental format routes to incremental validator",lambda:intake.validate(encoded({"schema":"eaief-owner-incremental-decisions-v1"}),catalog),"incremental_decisions")
    for field,value in (("packet_sha256","0"*64),("dag_sha256","0"*64),("effectiveness","PERMIT"),("entries",[]),
                        ("exported_at","2026-02-30T00:01:00Z")):
        rejected("invalid "+field,lambda:intake.validate(encoded({**doc,field:value}),catalog))
    for field,value in (("node_id","ENTRY-I-MODEL"),("definition_sha256","0"*64),("scope_id","SCOPE-W12-F02")):
        row = {**doc["entries"][0],field:value}
        rejected("substituted "+field,lambda:intake.validate(encoded({**doc,"entries":[row]}),catalog))
    rejected("duplicate object",lambda:intake.validate(encoded({**doc,"entries":doc["entries"]*2}),catalog))
    for label,material in (("empty",{}),("whitespace",{"needed":"\u3000 "}),("unknown",{"decision":"APPROVE"}),
               ("nontext",{"site":True}),("too long",{"site":"🏠"*10001}),("unrecognized status",{"status":"APPROVED"}),
               ("unrecognized mode",{"target_mode":"ALL"}),("wrong subject",{"subject_sha256":"B"*64}),
               ("bad date",{"window_start":"2026-02-29T12:00"}),("reversed window",{"window_start":"2026-02-02T00:00","window_end":"2026-02-01T00:00"}),
               ("credential in reference",{"account_ref":"password=qa-placeholder"})):
        rejected(label,lambda:intake.validate(encoded({**doc,"entries":[entry(first,material)]}),catalog))
    rejected("duplicate JSON key",lambda:intake.validate(b'{"schema":1,"schema":2}',catalog))
    with TemporaryDirectory(prefix="f4-admission-replay-") as td:
        base = Path(td)
        store = base/"inbox"
        attachment = base/"material-pending-review.txt"
        attachment.write_bytes("Controlled sample\r\n".encode("utf-8-sig"))
        rejected("unrelated attachment rejected before persistence",lambda:intake.record(raw,catalog,store,[("other",attachment)]))
        excluded = base/".env.sample"
        excluded.touch()
        rejected("credential container rejected before opening",lambda:intake.record(raw,catalog,store,[(first,excluded)]))
        check("invalid submission has no storage side effect",not store.exists())
        with ThreadPoolExecutor(max_workers=2) as pool:
            receipts = list(pool.map(lambda _:intake.record(raw,catalog,store),range(2)))
        check("parallel replays yield exactly one registration",sum(r["created"] for r in receipts)==1 and len({r["received_at"] for r in receipts})==1)
        item = intake.record(raw,catalog,store,[(first,attachment)])
        replay = intake.record(raw,catalog,store,[(first,attachment)])
        folder = store/item["response_sha256"]
        batch = folder/"attachments"/item["attachment_manifests"][0]
        blob = batch/intake.hashfile(attachment)
        check("same attachment batch idempotent",not replay["created"] and replay==item and intake.verify_store(store,catalog)["attachment_sets"]==1)
        check("raw bytes and original attachment exactly retained",(folder/"response.json").read_bytes()==raw and blob.read_bytes()==attachment.read_bytes())
        for name,file in (("raw",folder/"response.json"),("receipt",folder/"receipt.json"),("attachment",blob),("linked manifest",batch/"manifest.json")):
            backup = file.read_bytes()
            file.write_bytes(backup+b" ")
            rejected("modified "+name+" rejected",lambda:intake.verify_store(store,catalog))
            file.write_bytes(backup)
        for name,where in (("all attachments",folder/"attachments"),("entire response",folder)):
            outside = base/"hidden"
            where.rename(outside)
            rejected("missing "+name+" detected",lambda:intake.verify_store(store,catalog))
            outside.rename(where)
        latest = deepcopy(doc)
        latest["entries"] = [entry(first,{"needed":"Pending further clarification"})]
        intake.record(encoded(latest),catalog,store)
        check("separate partial return is retained, zero grants",intake.verify_store(store,catalog)==
              dict(responses=2,attachment_sets=1,authority_verified=False,permission_grants=0,stage_acceptances=0))
        submission = base/"submission.json"
        submission.write_bytes(raw)
        for args in (["check",str(submission)],["record",str(submission),"--attachment",first,str(attachment)],["verify"]):
            out = StringIO()
            with patch.object(intake,"STORE",base/"cli-inbox"),patch.object(sys,"argv",["f4_materials.py",*args]),redirect_stdout(out):
                status = intake.main()
            check("CLI "+args[0]+" returns only material status",status==0 and json.loads(out.getvalue())["permission_grants"]==0)
    check("real registry, dispatch, queue and legacy ledger byte-identical",before==controls())
    return dict(checked_at=datetime.now(timezone.utc).isoformat(),packet_sha256=catalog["packet_sha256"],dag_sha256=catalog["dag_sha256"],
                frozen=83,case_tests=len(matrix),orchestration_tests=2,f4_states=dict(Counter(r["status"] for r in rows.values())),
                legacy_answers=len(old_ids),legacy_enterprise_entries=8,incremental_candidates=len(recent),checks=results,
                control_sha256=before)


if __name__=="__main__":
    print(json.dumps(run(),indent=2,ensure_ascii=True))
