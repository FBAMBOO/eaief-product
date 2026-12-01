"""Independently reconcile CASE-01/02 technical evidence with the immutable DAG and original fixtures."""
from collections import defaultdict
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys

import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT=Path(__file__).resolve().parents[3]
INPUT=ROOT/".runtime/verified"
CASES=ROOT/"integrations/20261130/analysis-cases"


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def encoded(doc):
    return json.dumps(doc,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()


def physical():
    seed=INPUT/"F11/input_v1/pilot/fixture.py"
    with closing(runpy.run_path(str(seed))["make_db"]()) as source:
        source.execute("PRAGMA query_only=ON")
        native={key:[tuple(row) for row in source.execute("SELECT * FROM "+key+" ORDER BY rowid")]
                for key in ("work_fact","time_fact","employee_dim")}
    sums=defaultdict(lambda:[0,0])
    for column,t in enumerate(("work_fact","time_fact")):
        for _,emp,date,mode,number in native[t]:
            if mode!="production" or date[8:]>"20" or date[:7] not in {"2026-10","2026-11"}:continue
            team,=[team for person,team,start,end in native["employee_dim"] if emp==person and start<=date<end]
            sums[date[:7],team][column]+=number
    return [[*k,*v,v[0]/v[1]] for k,v in sorted(sums.items())],sha256(encoded(native)).hexdigest()


def review(out):
    report={}
    dag=INPUT/"plan/dispatch/dag.json"
    for i in (1,2):
        case=f"CASE-0{i}"
        node=f"W12-T0{i+4}"
        source=ROOT/"evidence"/node/f"local-sim-case0{i}-004"
        manifest=read(source/"manifest.json")
        frozen=read(source/"frozen.json")
        rows=read(source/"observations.json")
        a=[r["observed"] for r in rows]
        checks=[]
        def check(label,condition):
            if not condition:raise AssertionError((case,label))
            checks.append(label)
        check("raw file pins",all(digest(source/k)==v for k,v in manifest["raw"].items()))
        check("producer code and fixtures",all(digest(CASES/k)==v for k,v in manifest["scripts"].items()))
        check("DAG pin and ordered 21 observed outputs",
              frozen["dag_sha256"]==digest(dag) and frozen["case"]==next(n for n in read(dag)["nodes"] if n["id"]==node)["detail"]["case_spec"]
              and len(rows)==21 and all(r["step"]==s["run_id"] and r["expected"]==s["expected_artifact_or_state"] and r["observed"]
                                        for r,s in zip(rows,frozen["case"]["steps"],strict=True)))
        check("request actor, SIM environment and task continuity",
              a[1]["task_id"]==a[2]["task_id"]==case and a[1]["environment"]=="SIM" and a[1]["principal_ref"]=="analyst")
        check("native gate observation with a closed source gap",
              a[4]["decision"]=="Blocked" and a[10]["current"]["decision"]=="Ready" and a[4]["gaps"])
        for v,p in enumerate((a[11],a[17]["revised"]),1):
            sink=p["receiver"];receipt=p["receipt"]
            check(f"context {v} binding and receiver token count",
                  p["reference"]["revision"]==p["context"]["revision"]==v and sink["task"]==p["context"]["task_id"]==case
                  and sink["sha256"]==receipt["body_sha256"]==sha256(encoded(sink["body"])).hexdigest()
                  and len(sink["body"]["prompt"])==receipt["input_tokens"])
        check("candidate promotion requires a later decision",a[20]["history"]==[[1,"raw"],[2,"candidate"]] and a[20]["reader"]["error"]=="PermissionError")
        if i==1:
            gold,watermark=physical()
            v=a[18]; signed=v["signed"]; issued={}
            for side,field in (("artifact","original_artifact"),("readback","source_observation")):
                item=signed[side];body=item["document"];blob=rfc8785.dumps(body)
                Ed25519PublicKey.from_public_bytes(bytes.fromhex(item["key"])).verify(bytes.fromhex(item["signature"]),blob)
                check("Ed25519 "+side+" observations bound to observed source and task plan",
                      rfc8785.dumps(v[field])==blob and body["plan_digest"]==a[13]["digest"] and body["rows"]==gold and body["watermark"]==watermark)
                issued[side]=sha256(blob).hexdigest()
            check("independent keys and linked readback",signed["artifact"]["key"]!=signed["readback"]["key"]
                  and signed["readback"]["document"]["artifact_sha256"]==issued["artifact"])
            pred=INPUT/"F11/input_v1/pilot/actual_run.json"
            file_gold=[[r[k] for k in ("month","team","units","hours","productivity")] for r in read(pred)["query_rows"]]
            check("independent read-only physical grouping agrees with frozen P08 and measured response",
                  digest(pred)==frozen["oracle_sha256"] and a[15]["rows"]==gold==file_gold and watermark==a[15]["watermark"])
            check("same-total swapped groups rejected",a[16]["relabeled_verdict"]["validation"]["validation"]["status"]!="pass")
            check("noncausal within and composition measurements",a[19]["rates"]==[6,4] and a[19]["within"]==a[19]["mix"]==-1 and not a[19]["causal"])
            detail=dict(source_watermark=watermark,independent_rows=gold,M09_observation_hashes=issued)
        else:
            corpus=read(CASES/"rules.json");q=corpus["query"];expected=defaultdict(list)
            for name,doc in corpus["documents"].items():
                if (doc["department"],doc["term"])!=(q["department"],q["term"]):continue
                group="history" if (doc["kind"]=="decision" or not doc["valid_from"]<=q["as_of"]<doc["valid_until"]) else {"rule":"current","exception":"exceptions"}[doc["kind"]]
                expected[group].append(name)
            for group,names in expected.items():
                ans={r["citation"]["key"]:r for r in a[19][group]}
                check("independent date, department and content lookup "+group,set(ans)==set(names)
                      and all(ans[k]["citation"]["sha256"]==sha256(encoded(corpus["documents"][k])).hexdigest()
                              and ans[k]["statement"]==corpus["documents"][k]["statement"] for k in names))
            pred=CASES/"rule-oracle.json"
            check("predeclared rule oracle and unresolved question",digest(pred)==frozen["oracle_sha256"]
                  and read(pred)==a[18]["predetermined"] and a[19]["questions"])
            check("source withdrawal invalidated answer and context",
                  all(item["error"]=="PermissionError" for item in a[16]["withdrawal"].values()))
            detail=dict(source_based_groups=expected,M09_signature=None,run_19="registered rule oracle and independently reopened source classification")
        report[node]=dict(artifact=source.relative_to(ROOT).as_posix(),manifest_sha256=digest(source/"manifest.json"),checks=checks,
                          scope="engineering review from frozen local fixtures; enterprise signatures and field acceptance deferred",details=detail)
    out.mkdir(parents=True,exist_ok=False)
    (out/"review.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),"utf8")
    print({k:len(v["checks"]) for k,v in report.items()})


if __name__=="__main__":review(Path(sys.argv[1]))
