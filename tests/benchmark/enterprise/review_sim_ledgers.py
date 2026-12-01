"""Independently audit two read-only model ledgers, the signed cell universe and retained work-order effects."""
from collections import Counter
from contextlib import closing
from datetime import datetime
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[3]
F11=ROOT/".runtime/verified/F11"
def pin(raw):return sha256(raw).hexdigest()
def load(path):return json.loads(path.read_bytes())

def require(ok,message):
    if not ok:raise ValueError(message)

def full(keys,expected):
    return Counter(keys)==Counter(expected)

def audit(folder,expected,universe,case_domains):
    cfg=load(folder/"registration.json")
    require(cfg["tasks"]==universe["task_ids"] and cfg["variants"]==universe["variants"] and cfg["seeds"]==universe["seeds"],"Registered key lists differ")
    require(pin((folder/"sources.sqlite").read_bytes())==cfg["source_snapshot"],"Source snapshot mismatch")
    def open_db(path):
        db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)
        db.execute("BEGIN")
        return db
    with closing(open_db(folder/"sources.sqlite")) as src:
        scoped={t:{v[0] for v in src.execute("""SELECT s.pin FROM aliases a JOIN sources s USING(domain)
            WHERE a.task=? AND s.environment='SIM' AND s.role='analyst' AND s.live=1""",(t,))} for t in cfg["tasks"]}
        for t,domains in case_domains.items():
            require(set(domains)=={x for x, in src.execute("SELECT domain FROM aliases WHERE task=?",(t,))},"Input domain mismatch "+t)
    counts=Counter();stops=Counter();per_seed=Counter();usage=Counter();cells=[];t05={}
    with closing(open_db(folder/"observations.sqlite")) as db:
        require(db.execute("PRAGMA integrity_check").fetchone()==("ok",),"SQLite integrity")
        for t,v,s,status,rawq,rawr,rawobs in db.execute("SELECT task,variant,seed,status,request,response,observation FROM cells ORDER BY task,variant,seed"):
            q,r,obs=map(json.loads,(rawq,rawr,rawobs))
            require((t,v,s) in expected and pin(rawq)==obs["request_sha256"] and pin(rawr)==obs["response_sha256"],"Wrong key or altered wire")
            require(obs["transport"].startswith("127.0.0.1 ") and cfg["dataset"]==universe["dataset_sha256"],"Wrong transport/dataset")
            require(set(obs["source_pins"])<=scoped[t] and bool(obs["source_pins"])==(v!="baseline"),"Unbound task/source")
            require(q["seed"]==s and q["temperature"]==cfg["budget"]["temperature"] and q["n_predict"]==cfg["budget"]["output_tokens"],"Seed or generation budget changed")
            require(obs["ms"]>=0 and datetime.fromisoformat(obs["observed_at"])>=datetime.fromisoformat(obs["start"]),"Noncausal observation time")
            require(obs["formal_score"] is None and obs["external_cost"] is None,"Unobservable business or cost field")
            counts[status]+=1;per_seed[s]+=1;stops[r.get("stop_type")]+=1
            if status=="observed":
                timing=r["timings"]
                require(obs["usage"]==timing and r["generation_settings"]["seed"]==s and r["prompt"]==q["prompt"],"Provider/run provenance differs")
                require(r["stop"] is True and not r["truncated"] and r["content"].strip() and r["stop_type"] in {"limit","eos","word"},"Indeterminate native stop")
                require(timing["predicted_n"]==r["tokens_predicted"] and 0<r["tokens_predicted"]<=q["n_predict"] and r["tokens_evaluated"]>0,"Usage bounds")
                if r["stop_type"]=="limit":require(r["tokens_predicted"]==q["n_predict"],"Ceiling mismatch")
                usage.update(input_tokens=r["tokens_evaluated"],output_tokens=r["tokens_predicted"])
            if t=="T05":t05[(v,s)]=pin(rawr)
            cells.append((t,v,s))
    require(full(cells,expected),"Missing or duplicate matrix cells")
    missing=cells[1:]
    duplicate=cells+[cells[0]]
    replaced=cells[:-1]+[cells[0]]
    require(not full(missing,expected) and not full(duplicate,expected) and not full(replaced,expected),"Incomplete or duplicate input was accepted")
    return dict(database_sha256=pin((folder/"observations.sqlite").read_bytes()),registration_sha256=pin((folder/"registration.json").read_bytes()),
                source_sha256=cfg["source_snapshot"],model_sha256=cfg["model"],budget=cfg["budget"],cells=len(cells),
                per_seed=dict(per_seed),raw_status=dict(counts),termination=dict(stops),usage=dict(usage),
                removed_key_rejected=True,duplicate_rejected=True,duplicate_substituted_for_missing_rejected=True,
                unique_T05=len(t05),t05_predictions={v+"/"+str(s):h for (v,s),h in t05.items()})

def run(home,out,require_transfers):
    manifest_rel="tests/benchmark_manifest.example.json";data_rel="input_v1/benchmark/dataset.json"
    official=load(F11/manifest_rel);dataset=load(F11/data_rel)
    sign=F11/"f1/SIGNING_MANIFEST.sha256"
    require(pin(sign.read_bytes())==load(ROOT/"contracts/import.json")["f1_subject_sha256"],"Signed F1 subject")
    entries={line.split("  ",1)[1]:line.split("  ",1)[0] for line in sign.read_text("utf8").splitlines()}
    require(entries[manifest_rel]==pin((F11/manifest_rel).read_bytes()) and entries[data_rel]==official["dataset_sha256"]==pin((F11/data_rel).read_bytes()),"Signed inventory mismatch")
    wanted=set(product(official["task_ids"],official["variants"],official["seeds"]))
    require(len(wanted)==1008,"Original keys not unique")
    domains={r["id"]:r["case_id"] if isinstance(r["case_id"],list) else [r["case_id"]] for r in dataset["tasks"]}
    results={n:audit(home/n,wanted,official,domains) for n in ("matrix","matrix-concise")}
    transfers={}
    for name,result in results.items():
        transfer_file=home/name/"verified-transfers.json"
        if not transfer_file.is_file():continue
        rows=load(transfer_file);seen=set()
        for row in rows:
            key=row["variant"]+"/"+str(row["seed"])
            require(key not in seen and result["t05_predictions"][key]==row["candidate_output_sha256"],"Effect witness bound to wrong advisory row")
            seen.add(key)
            q=row["approved_request"]; receipt,=row["native_receipts"];after=row["after"];before=row["before"]
            require(before["state"]=="unverified" and before["receipt"] is None and after["state"]=="verified","Wrong source lifecycle")
            require(row["native_order"]==["W-100","A",8] and receipt[0]==q["intent"] and receipt[2:]==["B","A",7,8],"Wrong team transition")
            require(row["transport"]["receipt"]==receipt[1]==after["receipt"],"Native receipt mismatch")
        require(seen==set(result["t05_predictions"]),"Not all 42 work orders represented")
        transfers[name]=dict(source=pin(transfer_file.read_bytes()),one_receipt_per_cell=len(seen),readback="W-100 B/7 to A/8; independently approved isolated source effect")
    if require_transfers:require(bool(transfers),"Retained 42 native T05 trials not yet present")
    summary=dict(reviewer="Codex acceptance / independent read-only cell and source reconciliation",signed_f1=pin(sign.read_bytes()),
                 inventory_sha256=entries[manifest_rel],expected_keys=len(wanted),panels=results,T05=transfers,
                 formal_business_score=None,formal_acceptance=None)
    with out.open("x",encoding="utf8") as f:json.dump(summary,f,indent=2,ensure_ascii=False);f.write("\n")
    print({n:(r["cells"],r["termination"]) for n,r in results.items()},transfers)
if __name__=="__main__":
    run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),"--require-transfers" in sys.argv)
