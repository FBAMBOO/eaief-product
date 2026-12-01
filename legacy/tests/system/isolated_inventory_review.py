"""Second-reader audit against frozen archive bytes, native model receipts and the extracted candidate."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
from io import StringIO
from itertools import product
from pathlib import Path
import argparse
import csv
import gzip
import json
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[2]
SIM=ROOT/"evidence/isolated-development/20261130"
PLAN=ROOT/".runtime/verified/plan"
DISPATCH=ROOT/"evidence/admission/project-development/dispatch"

def read(p):return json.loads(p.read_bytes())
def pin(b):return sha256(b).hexdigest()
def rows(b):return list(csv.DictReader(StringIO(b.decode("utf-8-sig")),delimiter="\t"))
def record_pin(obj):return pin(json.dumps(obj,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode())

def audit(ledger,package):
    plan_package=ROOT.parent/"EAIEF_product-development-specification_F2-E3_G1-r1_zh.zip"
    assert pin(plan_package.read_bytes())=="2c784f7d3814875267f227a9b45be800ba929217cd01a7ad1a55a1605d09d6c0"
    with ZipFile(plan_package) as z:
        frozen={}
        for f in ("tasks/session_cards.json","dispatch/dag.json","trace/80-functional-requirements-implementation-and-acceptance.tsv","trace/source-requirements-and-semantic-matrix.tsv"):
            member,=[n for n in z.namelist() if n.endswith("/"+f)]
            frozen[f]=z.read(member);assert (PLAN/f).read_bytes()==frozen[f]
    data=read(ledger);cards={x["id"]:x for x in json.loads(frozen["tasks/session_cards.json"])["tasks"]}
    dag={n["id"]:n for n in json.loads(frozen["dispatch/dag.json"])["nodes"]}
    actual={r["card"]:r for r in data["cards"]}
    assert len(actual)==len(data["cards"])==160 and actual.keys()==cards.keys() and len(dag)==588
    original={r["node"]:r for r in rows((ROOT/"evidence/dispatch/tasks.tsv").read_bytes())}
    formal=Counter()
    for k,f in actual.items():
        assert f["original_acceptance"]==cards[k]["acceptance"] and f["project_deps"]==dag[k]["deps"]
        assert f["project_status"]==original[k]["project_development_status"]
        formal[(original[k]["formal_at_basis"],f["project_status"])]+=1
    assert data["project_card_counts"]==dict(Counter(r["project_status"] for r in actual.values()))
    fr={r["FR"]:r for r in rows(frozen["trace/80-functional-requirements-implementation-and-acceptance.tsv"])}
    assert len(fr)==len(data["fr"])==80
    for row in data["fr"]:
        src=fr[row["fr"]]
        assert row["source"]==src["Original artifact"] and row["implementation"]==src["main implementation card"] and row["tests"]==src["related system testing"].split()
    sem={r["semantic unit"]:r for r in rows(frozen["trace/source-requirements-and-semantic-matrix.tsv"])}
    assert len(sem)==len(data["semantic"])==748
    design_only=0
    for row in data["semantic"]:
        src=sem[row["id"]]
        assert row["source"]==src["Original source"] and row["criterion"]==src["answer key"]
        assert row["cards"]==src["system acceptance work card"].split() and row["tests"]==src["sign-off system test cases"].split()
        assert row["design_cards"]==src["design audit task"].split() and row["oracle_source"]==src["verify source"]
        if not row["cards"]:assert row["design_cards"]==["W00-T02"];design_only+=1
    assert design_only==48
    for ref in [*data["input_pins"],*data["project_inputs"].values(),*sum(data["evidence_groups"].values(),[])]:
        assert pin((ROOT/ref["path"]).read_bytes())==ref["sha256"]
    claims=read(SIM/"findings/readback.json")["findings"];findings=set()
    for finding in claims:
        cid=finding["card"];name=finding["finding"]
        assert name==dag[cid]["detail"]["finding_id"] and finding["formal_closure"] is None and name not in findings
        findings.add(name)
        archive=DISPATCH/finding["archive"]["path"]
        assert pin(archive.read_bytes())==finding["archive"]["sha256"]
        with ZipFile(archive) as z:raw=z.read(finding["member"])
        assert pin(raw)==finding["member_sha256"]
        source=json.loads(raw) if finding["member"].endswith(".json") else [json.loads(r) for r in raw.splitlines()]
        for selected in finding["selected_controls"]:
            r=source[selected["row"]-1]
            assert pin(json.dumps(r,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")).encode())==selected["observation_sha256"]
            assert r["expected"]==r["actual" if "actual" in r else "observed"]
    assert len(findings)==32
    spec=read(ROOT/".runtime/verified/F11/tests/benchmark_manifest.example.json")
    assert pin((ROOT/".runtime/verified/F11/input_v1/benchmark/dataset.json").read_bytes())==spec["dataset_sha256"]
    keys=set(product(spec["task_ids"],spec["variants"],spec["seeds"]));assert len(keys)==1008
    shard_keys=set()
    for i in range(1,25):
        card=f"W12-B{i:02}"
        shard=dag[card]["detail"]["benchmark_shard"]
        shard_keys.update(product([shard["task_id"]],shard["variants"],shard["seeds"]))
        assert {"matrix_business","matrix","matrix_review",f"case{i:02}" if i<=6 else "AC"}<=set(actual[card]["evidence_groups"])
    assert keys==shard_keys
    response_pins={k:{} for k in keys}
    for label in ("matrix","matrix-concise"):
        dbpath=SIM/label/"observations.sqlite"
        with closing(sqlite3.connect(dbpath.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            visited=set()
            for t,v,s,req,res,obs in db.execute("SELECT task,variant,seed,request,response,observation FROM cells"):
                key=(t,v,s);assert key in keys and key not in visited;visited.add(key)
                pins=json.loads(obs)
                assert pin(req)==pins["request_sha256"] and pin(res)==pins["response_sha256"]
                assert pins["formal_score"] is None
                response_pins[key][label]=pin(res)
            assert visited==keys
    combined_file,=[ROOT/r["path"] for r in data["evidence_groups"]["matrix_business"] if "/combined-" in r["path"]]
    combined=read(combined_file)
    assert combined["key_count"]==1008 and combined["advisory_model_outputs"]==2016 and combined["formal_business_score"] is None
    cells_file=combined_file.with_name("cells.jsonl.gz")
    assert combined["rows_sha256"]==pin(cells_file.read_bytes())
    traces={};effects={}
    for name,digest in combined["inputs"].items():
        src=ROOT/name
        assert pin(src.read_bytes())==digest
        if name.endswith(".jsonl.gz"):
            with gzip.open(src,"rb") as f:
                for line in f:
                    row=json.loads(line)
                    assert row["readback"]["state"]=="verified"
                    traces[row["task"],row["variant"],row["seed"],row["case"]]=record_pin(row)
        elif src.suffix==".sqlite":
            with closing(sqlite3.connect(src.resolve().as_uri()+"?mode=ro",uri=True)) as db:
                for t,v,s,authority in db.execute("SELECT task,variant,seed,authority FROM bindings"):
                    effects[t,v,s]=(name,record_pin(json.loads(authority)))
        else:
            payload=read(src)
            for row in (payload if isinstance(payload,list) else payload["rows"]):
                effects[row.get("task","T05"),row["variant"],row["seed"]]=(name,record_pin(row))
    grouped=set();trace_count=0;effect_count=Counter()
    with gzip.open(cells_file,"rb") as f:
        for line in f:
            cell=json.loads(line)
            key=(cell["task"],cell["variant"],cell["seed"])
            assert key not in grouped and cell["drafts"]==response_pins[key]
            grouped.add(key)
            assert len(cell["business"])==int(key in effects)
            for item in cell["business"]:
                assert (item["evidence"],item["row_sha256"])==effects[key]
                effect_count[item["method"]]+=1
            expected={key[0].replace("T-AC-","T-AC")+"-"+s for s in "PNR"} if key[0].startswith("T-AC-") else set()
            assert {r["case"] for r in cell["traces"]}==expected and len(expected)==len(cell["traces"])
            for item in cell["traces"]:
                assert item["readback_sha256"]==traces[(*key,item["case"])]
                trace_count+=1
    assert grouped==keys and len(effects)==combined["distinct_cells_with_new_business_run"]==336
    assert effect_count==combined["new_business_runs"] and trace_count==len(traces)==combined["acceptance_readbacks"]==2268
    archive_pin=pin(package.read_bytes())
    bound_package,=[r for r in data["evidence_groups"]["product_candidate"] if r["path"].endswith("/EAIEF-SIM.zip")]
    assert bound_package["sha256"]==archive_pin and read(package.with_name("readback.json"))["candidate_sha256"]==archive_pin
    assert all(g["state"]=="OBSERVED" and not g["missing"] and not g["changed"] for g in data["isolated_queue"].values())
    assert all(f"case{i:02}" in actual[f"W12-T{i+4:02}"]["evidence_groups"] for i in range(1,7))
    with TemporaryDirectory(prefix="eaief-inventory-review-") as tmp,ZipFile(package) as z:
        home=Path(tmp)
        members=z.namelist(); other=set(members)-{"inventory.json"}; inventory=json.loads(z.read("inventory.json"))
        assert len(set(members))==len(members) and set(inventory)==other
        for name,d in inventory.items():
            assert not (name.startswith("/") or ".." in Path(name).parts) and pin(z.read(name))==d
        needed=["ops/open_workspace.ps1","ops/unpack.py","integrations/20261130/context-inspector/reviewed_profile_gate.py",
               "integrations/20261130/analysis-workspace/read_matrix.py","evidence/W12-T05/local-sim-case01-004/observations.json",
               "evidence/W12-T06/local-sim-case02-004/observations.json"]
        revised_files=["reviewed_knowledge_invalidation.py","development-components.json","archived_resource.py","workspace.py"]
        assert set(needed)|{f"integrations/20261130/context-inspector/{name}" for name in revised_files}<=other
        for name in revised_files:
            path=f"integrations/20261130/context-inspector/{name}"
            assert (ROOT/path).read_bytes()==z.read(path)
        z.extractall(home)
        output=json.loads(subprocess.check_output([sys.executable,"-I","-B","-X","utf8",home/needed[3],"--task","T02",
                 "--variant","D_full","--seed","42","--round","matrix"],cwd=home))
        assert output["business_observation"]["current"]=="v2" and output["formal_score"] is None and output["model_draft"]["response_sha256"]
    return dict(scope="Independent local engineering readback",frozen_plan_sha256=pin(plan_package.read_bytes()),ledger_sha256=pin(ledger.read_bytes()),
                package_sha256=archive_pin,package_members=len(inventory),package_matrix_readback="T02/D_full/42: current v2, no formal grading",
                tasks=len(actual),FR=len(fr),semantic=len(sem),design_review_without_system_case=design_only,dag=len(dag),findings=len(findings),
                matched_raw_findings_controls=sum(len(f["selected_controls"]) for f in claims),unique_matrix_keys=len(keys),raw_model_responses=2016,
                combined_manifest=str(combined_file.relative_to(ROOT).as_posix()),combined_manifest_sha256=pin(combined_file.read_bytes()),
                observed_distinct_business_keys=len(effects),new_business_run_kinds=dict(effect_count),scoped_readbacks=trace_count,
                individual_acceptance_cases=len({k[3] for k in traces}),shards_with_bound_business_groups=24,
                observed_evidence_groups=len(data["isolated_queue"]),project_counts=data["project_card_counts"],
                baseline_to_project={k+"/"+v:n for (k,v),n in formal.items()},project_ready=data["project_ready"],formal_release=None)

if __name__=="__main__":
    cli=argparse.ArgumentParser();cli.add_argument("ledger",type=Path);cli.add_argument("package",type=Path);cli.add_argument("out",type=Path)
    args=cli.parse_args();result=audit(args.ledger,args.package)
    args.out.mkdir(parents=True,exist_ok=False)
    (args.out/"review.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),"utf8")
    print(result)
