"""Replay current source authority, exact hard atoms and the real exit bytes of the context service."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/context"),str(ROOT/"tests/sources")]
from context_fixture import authority
from native_model import LocalModel
from seal import seal
from source_fixture import claim,publish


def expected_rows(case,arm):
    req=case["req"]
    return [r for r in case["snap"]["items"] if r["approved"] is True and r["tenant"]==req["tenant"] and r["scope"]==req["scope"]
            and r["valid_from"]<=req["as_of"]<r["valid_until"] and r["known"]<=req["as_of"] and (arm=="full" or r["kind"] in req["required"])]


def run(inputs,pg,runtime,weights,vector,embedding,out):
    from eaief.context import ContextService
    from eaief.retrieval.bounded import BoundedRetrieval,parser
    out.mkdir(parents=True,exist_ok=False)
    all_cases=json.loads((inputs/"E2/context/evidence/fixtures.json").read_bytes())
    cases=[next(c for c in all_cases if c["family"]==f) for f in sorted({c["family"] for c in all_cases})]
    meter=LocalModel(inputs,runtime,weights)
    checks=[]
    def check(name,want,got):
        checks.append(dict(case=name,expected=want,actual=got,passed=want==got))
        if not checks[-1]["passed"]:raise AssertionError(checks[-1])
    with authority(inputs,pg,out,cases) as a:
        def service():
            return ContextService(a["catalog"],a["gate"],out/"contexts.sqlite",meter.tokenize,a["resolve_credential"])
        svc=service()
        def denied(name,op):
            sent=len(a["receiver"])
            try:op()
            except (ValueError,PermissionError):check(name,True,True)
            else:check(name,True,False)
            check(name+"/no delivery",sent,len(a["receiver"]))
        for c in cases:
            task=c["case"]
            for arm in ("full","lexical","reference"):
                label=task+"/"+arm
                ref=svc.prepare(task,c["question"],arm)
                packet=svc.reopen(ref)
                a["catalog"].registry._check("ContextPackage",packet["context"])
                actual=packet["documents"]
                gold=expected_rows(c,arm)
                check(label+"/actual native hard fields",sorted((r["kind"],r["text"],r["unit"]) for r in gold),
                      sorted((r["kind"],r["text"],r["unit"]) for r in actual))
                check(label+"/scope-bound F11 fields",["site_east","analyst",task,str(c["req"]["epoch"])],
                      [packet["context"][k] for k in ("tenant","subject_ref","task_id","policy_epoch")])
                check(label+"/stable ref after reopen",ref,service().prepare(task,c["question"],arm))
                with closing(sqlite3.connect((out/"contexts.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
                    check(label+"/source-addressed bytes",True,all(r["evidence_ref"]["id"]==r["source_sha256"] and
                          a["observer"].execute("SELECT count(*) FROM eaief_catalog.source_evidence WHERE source_digest=%s AND authorized AND attested",
                                               (r["source_sha256"],)).fetchone()[0]==1 for r in actual))
                receipt=svc.deliver(ref)
                log=a["receiver"][-1]
                check(label+"/independent exit token IDs",meter.tokenize(packet["prompt"]),log["body"]["prompt"])
                check(label+"/no lost atoms in model prompt",True,all(r["text"] in packet["prompt"] for r in gold if r["kind"] in c["req"]["required"]))
                check(label+"/actual receiver hash",log["sha256"],receipt["body_sha256"])
                check(label+"/verified numeric budget",True,receipt["input_tokens"]+receipt["output_cap"]<=packet["context"]["budget"]["input_tokens"])
        other=cases[-1];name=other["case"]
        catalog=a["catalog"]
        base=a["grants"][name]
        ranked_entity=next(r["source_ref"]["id"] for r in reversed(svc.reopen(svc.prepare(name,other["question"],"reference"))["documents"]))
        publish(a["db"],"site_east","file","retrieval-grant",claim(dict(principal="A-public",namespace="site_east/file",profile="E3-P05-v8"),
                1,0,field="principal",end=2**52))
        catalog.capture("retrieval-grant",1)
        desc=publish(a["db"],"site_east","file","id:98",claim({"entity":ranked_entity},1,0,field="d",end=2**52))
        catalog.capture("id:98",1)
        a["grant"](name,2,dict(question="id:98",rank_map={"98":dict(entity=ranked_entity,descriptor_sha256=desc)}))
        with parser(vector,inputs,embedding,1000) as search:
            enhanced=ContextService(catalog,a["gate"],out/"contexts.sqlite",meter.tokenize,a["resolve_credential"],ranker=BoundedRetrieval(catalog,search))
            enhanced_ref=enhanced.prepare(name,"id:98","enhanced")
            selected=enhanced.reopen(enhanced_ref)
            check("qualified v8 optional rank reordered authorized source atom",ranked_entity,selected["documents"][0]["source_ref"]["id"])
            check("enhancement cannot discard hard units",set(base["required"])=={r["kind"] for r in selected["documents"]},True)
            enhanced.deliver(enhanced_ref)
            a["grant"](name,3,dict(question="id:98",rank_map={"98":dict(entity="not-visible",descriptor_sha256=desc)}))
            denied("ranker has no authority over extra sources",lambda:enhanced.deliver(enhanced_ref))
        c=cases[0];task=c["case"];base=a["grants"][task];ref=svc.prepare(task,c["question"],"reference")
        with closing(sqlite3.connect(out/"contexts.sqlite",isolation_level=None)) as db:
            target=(ref["id"],ref["revision"])
            saved=db.execute("SELECT package FROM contexts WHERE id=? AND revision=?",target).fetchone()[0]
            for field,val in (("subject_ref","other"),("task_id","other-task"),("evidence_refs",[]),("pinned_refs",[])):
                body=json.loads(saved)
                body[field]=val
                db.execute("UPDATE contexts SET package=? WHERE id=? AND revision=?",(json.dumps(body).encode(),*target))
                denied("changed persisted "+field,lambda:svc.deliver(ref))
            db.execute("UPDATE contexts SET package=? WHERE id=? AND revision=?",(saved,*target))
        denied("foreign context tenant",lambda:svc.deliver(dict(ref,tenant="site_west")))
        denied("boolean revision",lambda:svc.deliver(dict(ref,revision=True)))
        denied("caller-supplied unregistered question",lambda:svc.prepare(task,c["question"]+" changed","reference"))
        a["gate_db"].execute("UPDATE grants SET enabled=0 WHERE task=?",(task,))
        denied("source gate revoked before reopening",lambda:svc.deliver(ref))
        a["gate_db"].execute("UPDATE grants SET enabled=1 WHERE task=?",(task,))
        a["grant"](task,2,dict(destination="changed"))
        denied("new destination cannot reuse old package",lambda:svc.deliver(ref))
        a["grant"](task,3,dict(epoch=True))
        denied("bool policy epoch refused",lambda:svc.prepare(task,c["question"],"lexical"))
        a["grant"](task,4,dict(token_budget=1))
        denied("actual tokens exceed current budget",lambda:svc.deliver(svc.prepare(task,c["question"],"lexical")))
        a["grant"](task,5)
        new=svc.prepare(task,c["question"],"reference")
        check("policy revisions acquire distinct context revision",True,new["revision"]>ref["revision"])
        atom=next(r for r in svc.reopen(new)["documents"] if r["kind"]=="value")
        entity=atom["source_ref"]["id"]
        original=next(r for r in c["snap"]["items"] if r["root"]==atom["root"] and r["text"]==atom["text"])
        a["item"](task,entity,dict(original,tenant="site_east",text="Do not use 21 days; use 12 months.",unit="months"),2)
        denied("corrected units and negation refuse prior semantic pin",lambda:svc.deliver(new))
        newer=svc.prepare(task,c["question"],"reference")
        curr=svc.reopen(newer)
        check("negated source words retained",True,"Do not use 21 days; use 12 months." in curr["prompt"])
        a["item"](task,entity,dict(original,tenant="site_east",text="Amount minus 86.",unit="new-unit",known=20),3)
        a["grant"](task,6,dict(known_at=21))
        late=svc.prepare(task,c["question"],"lexical")
        rendered=svc.reopen(late)
        check("separate valid and later recorded cutoff, unit outside sentence",True,"Amount minus 86." in rendered["prompt"] and "new-unit" in rendered["prompt"])
        a["db"].execute("UPDATE eaief_catalog.source_evidence SET authorized=false WHERE tenant='site_east' AND source_key='file' AND entity_id=%s",(entity,))
        denied("later native source authority withdrawn",lambda:service().deliver(newer))
        (out/"receiver.json").write_text(json.dumps(a["receiver"],indent=2),encoding="utf8")
    (out/"checks.jsonl").write_text("".join(json.dumps(r)+"\n" for r in checks),encoding="utf8")
    seal(ROOT,"W06-T02",out,["src/eaief/context/__init__.py","src/eaief/context/_package.py","src/eaief/catalog/__init__.py",
         "src/eaief/gates/profiles/__init__.py","tests/context/product.py","tests/context/context_fixture.py","tests/context/native_model.py",
         "tests/catalog/source_fixture.py","experiments/W06/context_package.py","src/eaief/retrieval/bounded/__init__.py","src/eaief/retrieval/bounded/worker.py"],
         "Actual bounded F11 ContextPackage, three local strategies, current M02/M03 and W05 gate, programmatic immutable refs, real native "
         "tokenizer, independent loopback receiver. No enterprise quality/price/threshold measurement here.",
         "service/python -I -B tests/context/product.py <inputs> <pg> <signed llama dir> <gguf> <vector python> <embedding directory> <new output>")


if __name__=="__main__":
    run(*(Path(a).resolve() for a in sys.argv[1:]))
