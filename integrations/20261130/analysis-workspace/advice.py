"""Cited local rule advice with a separate, non-authoritative model draft."""
import argparse
from contextlib import closing
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory,gettempdir

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import analysis
sys.path.insert(0,str(analysis.ROOT/"tests/benchmark/synthesis"))
from sim_sources import packet
from native_model import LocalModel

QUESTION="Are new employees counting on productivity?"
DEPARTMENT="ACME-SIM"
KNOWN_ON="2026-11-24"
FILE_DIGEST="1e169a82bef96bb477332e77d1f84ab6eaf2e8114f5996e4a2fd10ae7ad0e28f"
SOURCES=(("SRC-policy",2,"rule"),("SRC-ssrs",1,"decision"),("SRC-decision",1,"decision"))
GRAMMAR=r'''root ::= "{\"numerator\":" mode ",\"denominator\":" mode ",\"legacy_denominator\":" mode ",\"repair\":" repair "}"
mode ::= "\"include\"" | "\"exclude\"" | "\"unknown\""
repair ::= "\"confirmed\"" | "\"unknown\""'''
INSTRUCTION=("Answer the production efficiency issue of employee training business based on current search records. Line-by-line training operations processing of current calibre molecules, denominators and old report denominators."
             "include represents the inclusion,exclude Express exclusion,unknown It means the record is not specified. the final entry of the old report’s rectification status."
             "Based on the effective date, source responsibility, and original text, no speculation on source or rectification.")


def wire(doc):
    return json.dumps(doc,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


def model():
    temp=Path(gettempdir())
    return LocalModel(analysis.INPUTS,temp/"e3q11-llama",temp/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")


class RuleAdvice:
    def __init__(self,home):
        policy_file=next((analysis.INPUTS/"F11/input_v1").glob("DEL-07_*.md"))
        raw=policy_file.read_bytes()
        if sha256(raw).hexdigest()!=FILE_DIGEST:
            raise ValueError("Registered source archive differs")
        self.native=analysis.NativeKnowledge(home,tenants=["site_east"])
        self.variants=json.loads((analysis.INPUTS/"F11/tests/benchmark_manifest.example.json").read_bytes())["variants"]
        self.refs=[]
        for name,version,kind in SOURCES:
            prefix=f"| {name}@{version} |"
            line_no,line=next((n,r) for n,r in enumerate(raw.decode("utf8").splitlines(),1) if r.startswith(prefix))
            effective=re.search(r"(\d{4}-\d\d-\d\d) It’s working",line)
            document=dict(kind=kind,department=DEPARTMENT,term="training case",statement=line,
                          valid_from=effective.group(1) if effective else KNOWN_ON,valid_until="2026-11-25",
                          archive_sha256=FILE_DIGEST,line=line_no)
            meta,body,test,decision=self.native.content("site_east",name,version,text=analysis.encoded(document).decode())
            self.service("author").feedback(meta,body)
            for role,rev,state,proof in (("verifier",2,"verified",test),("business_approver",3,"accepted",decision),("publisher",4,"active",None)):
                self.service(role).transition(name,version,rev,state,proof_ref=proof)
            self.refs.append((name,version))

    def service(self,role):
        return self.native.service(analysis.INPUTS,role,"site_east")

    def eligible(self,as_of):
        when=date.fromisoformat(as_of)
        if as_of!=KNOWN_ON:
            return {}
        docs={}
        for key,version in self.refs:
            try:
                raw=self.service("reader").read(key,version,analysis.SCOPE)
            except (ValueError,PermissionError):
                continue
            body=json.loads(raw)
            if (body["department"]==DEPARTMENT and body["term"]=="training case" and
                    date.fromisoformat(body["valid_from"])<=when<date.fromisoformat(body["valid_until"])):
                docs[key]=dict(version=version,body=body,pin=sha256(raw).hexdigest())
        return docs

    def recommendation(self,infer,variant,seed,as_of=KNOWN_ON):
        if variant not in self.variants or type(seed) is not int:
            raise ValueError("Use a registered variant and integer seed")
        docs=self.eligible(as_of) if variant!="baseline" else {}
        with closing(sqlite3.connect(":memory:")) as idx:
            idx.executescript("CREATE TABLE aliases(task,domain); CREATE TABLE sources(domain,kind,name,body,pin,environment,role,live)")
            idx.execute("INSERT INTO aliases VALUES('T02','CASE-02')")
            for name,r in docs.items():
                origin=r["body"]
                idx.execute("INSERT INTO sources VALUES('CASE-02','data',?,?,?,'SIM','analyst',1)",
                            (name,wire(dict(source=name,revision=r["version"],statement=origin["statement"])).decode(),r["pin"]))
                idx.execute("INSERT INTO sources VALUES('CASE-02','definition',?,?,?,'SIM','analyst',1)",
                            (name+" effective scope",wire(dict(department=origin["department"],valid_from=origin["valid_from"],
                             observed_on=KNOWN_ON,archive_line=origin["line"])).decode(),r["pin"]))
            parts,pins,operations=packet(idx,"T02",QUESTION,["CASE-02"],variant)
        visible="\n".join(parts) if parts else "(no source records)"
        req=dict(prompt=f"<|im_start|>system\n{INSTRUCTION}<|im_end|>\n<|im_start|>user\n{QUESTION}\nAs of {as_of}.\nSource records:\n{visible}<|im_end|>\n<|im_start|>assistant\n",
                 grammar=GRAMMAR,seed=seed,n_predict=160,temperature=0,stop=["<|im_end|>"],cache_prompt=False)
        try:
            response=infer(wire(req))
        except (OSError,TimeoutError,ValueError,RuntimeError) as exc:
            response={"status":"model_unavailable","error_type":type(exc).__name__}
        try:
            suggestion=json.loads(response["content"])
        except (ValueError,KeyError):
            suggestion=None
        if response.get("truncated") or response.get("stop_type")=="limit":
            suggestion=None
        ready=bool(docs) and len(docs)==len(self.refs) and self.eligible(as_of)==docs
        final=dict(status="pending_verification",text="To be verified: The current system, the old statements and the responsible decision within the current readout range are not yet adequate.",facts=None,citations=[])
        if ready:
            try:
                observed=analysis.answer_rules(self.service("reader"),self.refs,analysis.SCOPE,department=DEPARTMENT,term="training case",as_of=as_of)
            except (PermissionError,ValueError):
                observed=None
            if observed and self.eligible(as_of)==docs:
                final=render(observed,docs,final)
        return dict(question=QUESTION,as_of=as_of,variant=variant,seed=seed,final=final,model_draft=suggestion,
                    draft_authority=False,model_request=req,model_response=response,retrieval=dict(pins=pins,operations=operations,
                    returned={n:{"revision":r["version"],"content_sha256":r["pin"]} for n,r in docs.items()}))


def render(observed,docs,waiting):
    if observed["status"]!="cited" or len(observed["current"])!=1:
        return waiting
    items={r["citation"]["key"]:r for r in [*observed["current"],*observed["history"]]}
    if set(items)!=set(docs) or any(items[n]["citation"]["sha256"]!=r["pin"] or not items[n]["applies"] for n,r in docs.items()):
        return waiting
    rule=items["SRC-policy"]["statement"]
    owner=items["SRC-decision"]["statement"]
    legacy=items["SRC-ssrs"]["statement"]
    if "confirm v2 authority/Scope of applicability" not in owner or items["SRC-policy"]["citation"]["revision"]!=2:
        return waiting
    current=next((v for phrase,v in (("Exclude training.","exclude"),("Include training","include")) if phrase in rule),None)
    deployed=next((v for phrase,v in (("count training in denominator","include"),("Training excluded from denominator","exclude")) if phrase in legacy),None)
    if not current or not deployed:
        return waiting
    citations=[r["citation"]|{"file_sha256":FILE_DIGEST,"line":docs[k]["body"]["line"]} for k,r in items.items()]
    return dict(status="cited",facts=dict(numerator=current,denominator=current,legacy_denominator=deployed,repair="unknown"),
                text=f"As at {KNOWN_ON}, by {docs['SRC-policy']['body']['valid_from']} in force v2 Caliber, training{'Excluded from' if current=='exclude' else 'count'}Production efficiency molecules and denominator."
                     f"Old Report{'count' if deployed=='include' else 'Exclude'}Trained hours; corrections pending verification.",citations=citations)


def main(argv):
    parser=argparse.ArgumentParser(description="Read the registered synthetic training-case rule with a model draft.")
    parser.add_argument("--variant",default="D_full")
    parser.add_argument("--seed",type=int,default=42)
    parser.add_argument("--as-of",default=KNOWN_ON)
    args=parser.parse_args(argv)
    with TemporaryDirectory(prefix="eaief-rule-advice-",ignore_cleanup_errors=True) as tmp:
        service=RuleAdvice(Path(tmp))
        try:
            runtime=model()
            with runtime.server() as infer:
                answer=service.recommendation(infer,args.variant,args.seed,args.as_of)
        except (OSError,TimeoutError,ValueError,RuntimeError) as unavailable:
            def unavailable_model(_):
                raise RuntimeError("Draft model unavailable") from unavailable
            answer=service.recommendation(unavailable_model,args.variant,args.seed,args.as_of)
    published={k:answer[k] for k in ("question","as_of","final","model_draft","draft_authority")}
    if answer["final"]["status"]!="cited":
        published["model_draft"]=None
    return published
