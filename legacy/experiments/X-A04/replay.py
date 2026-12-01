"""Re-evaluate both public panels, compare exact scope rows and exercise a real epoch change."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()


def run(inputs, model, out, perform):
    e3,e2=inputs/"E3",inputs/"E2"
    candidate=e3/"p05"
    pinned={p.name:sha(p) for p in candidate.glob("candidate-pin*.json")}
    assert pinned["candidate-pin-v8.json"]=="3432a4802292b5d18467df407d20ae83376b61808ca25d42485a9716c6c7b0d0"
    for name in pinned:
        lock=json.loads((candidate/name).read_bytes())
        assert all(sha(candidate/n)==h for n,h in lock["files_sha256"].items())
    sys.path.insert(0,str(candidate))
    from engine_v8 import Engine
    out.mkdir(exist_ok=True,parents=True)
    overview=[]
    for panel in ("panel5","panel8"):
        p=e3/"review"/panel
        d=out/panel
        if perform:
            if d.exists():raise FileExistsError(d)
            subprocess.run([sys.executable,"-B",str(e3/"review/panel4/evaluate.py"),str(p),str(e2),str(candidate),str(model),str(d),"--version","8"],check=True)
        gold={r["key"]:r for raw in (p/"gold.jsonl").read_bytes().splitlines() for r in [json.loads(raw)]}
        raw=[json.loads(x) for x in (d/"candidate.jsonl").read_bytes().splitlines()]
        assert len(raw)==len(gold) and {r["key"] for r in raw}==gold.keys()
        summary=json.loads((d/"versus_lexical.json").read_bytes())["per_scale"]
        timing=json.loads((d/"run.json").read_bytes())["build_seconds"]
        for scale in (1000,100000,1000000):
            subset=[r for r in raw if gold[r["key"]]["scale"]==scale]
            by_stratum={}
            for r in subset:
                g=gold[r["key"]]; counts=by_stratum.setdefault(g["stratum"],[0,0]);counts[1]+=1
                counts[0]+=set(r["rank"])==set(g["expected"])
            positives=[r for r in subset if gold[r["key"]]["expected"]]
            negatives=[r for r in subset if not gold[r["key"]]["expected"]]
            assert all(ok==n for ok,n in by_stratum.values())
            assert len(positives)==(224 if panel=="panel5" else 128) and len(negatives)==(256 if panel=="panel5" else 128)
            stats=summary[str(scale)]["all"]["candidate"]
            assert stats["unsafe_queries"]==stats["protocol_errors"]==0
            overview.append(dict(panel=panel,scale=scale,strata_correct_total=by_stratum,positive=len(positives),
                        negative=len(negatives),cold_seconds=timing[str(scale)],hot_p95_ms=stats["p95_ms"],
                        query_sha256=sha(p/"inputs.jsonl"),gold_sha256=sha(p/"gold.jsonl"),raw_rankings=sha(d/"candidate.jsonl")))
    revocations=[]
    for scale in (1000,100000,1000000):
        with tempfile.TemporaryDirectory() as db,Engine(scale,db,model) as engine:
            def probe(label,principal,query,expected):
                result=engine.search(principal,query)
                revocations.append(dict(scale=scale,label=label,principal=principal,query=query,expected=expected,response=result))
                assert result["rank"]==expected
            probe("A visible","A-public","id:98",[98])
            probe("B private foreign reference","A-public","id:104",[])
            probe("unknown principal","unknown","id:98",[])
            probe("old revision","A-public","id:97",[])
            probe("B before","B-public","id:102",[102])
            engine.revoke("A",12)
            probe("A revoked","A-public","id:98",[])
            probe("B still available","B-public","id:102",[102])
    (out/"summary.json").write_text(json.dumps(dict(candidate_chain=pinned,panels=overview,revocation=revocations,
                           first_exposure="none; both sealed historical panels were previously published"),indent=2),encoding="utf8")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    for k in ("inputs","model","out"):p.add_argument(k,type=Path)
    p.add_argument("--existing-ranks",action="store_true");a=p.parse_args()
    run(a.inputs,a.model,a.out,not a.existing_ranks)
