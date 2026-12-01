"""Reconcile local AC observations with the 54 unchanged frozen system cases."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[4]
BASE=ROOT/"evidence/synthetic-acceptance/20261130"
FROZEN=ROOT/".runtime/verified/E1/planning/54-system-cases.json"

# Every selector selects named observed assertions or original numbered scene steps.
# Reused components do not assert an unexecuted end-to-end path.
RULES={
1:[{"scene1":r"RUN-(06|09|14|16|19|20)","analytics":r"/clean |independent signed","relations":r"none/mapping probes"},
   {"scene1":r"RUN-(05|11)","analytics":r"/absent metric|/missing actual business","relations":r"none/mapping probes"},
   {"analytics":r"/valid_scd|/scd actual|/clean source-key","relations":r"none/mapping probes"}],
2:[{"api":r"(list_sources|get_sources|list_evidence)/accepted","adapter":r"frozen SourceDescriptor|no private historic","registry":r"authorized-versioned-capability-list|/typed-proposal|/unknown-source-version","http":r"invalid-shape"},
   {"api":r"propose_information/(ineligible-local-role|server-denial|unauthorized-not-sent)","http":r"other-tenant|other-principal","registry":r"/old-read|/arbitrary-fact-overwrite|dry-run-zero-authoritative"},
   {"adapter":r"durable distinct seen cursors|tombstone|independent deletion state|checkpoint after reopen"}],
3:[{"relations":r"identity|unmapped candidate|exact mapping|unit/grain|independent attestations","temporal":r"two explicitly open"},
   {"relations":r"homonymous|native and mirrored|unit/grain|unmapped candidate","temporal":r"at-correction|two explicitly open"},
   {"relations":r"invalidates existing consumer|unmapped candidate|live source grant withdrawn|exact mapping"}],
4:[{"temporal":r"before-correction|at-correction|pinned-view|two explicitly open","relations":r"old copy no longer|invalidation","context":r"denies changed input"},
   {"temporal":r"uncaptured-tombstone|pinned-view","relations":r"live source grant withdrawn|old temporal report","context":r"no transfer"},
   {"temporal":r"pinned-view|at-correction|before-correction|two explicitly open","relations":r"old temporal report"}],
5:[{"gate":"@","gate_other":r"T-AC05-N / cycle","scene1":r"RUN-(05|11)"},
   {"gate":"@","scene1":r"RUN-(05|11)"},{"gate":"@","relations":r"persisted invalidation"}],
6:[{"gate":"@"},{"gate":"@"},{"gate":"@"}],
7:[{"gate":"@","budget":r"budget exhausted|no double charge|checkpoint age|dependent cannot unblock"},
   {"budget":r"last unit one winner|no double charge|used answer not reusable|one claimant per revision","gate_other":r"T-AC07-P / unfinished"},
   {"gate":"@","budget":r"last unit one winner|no double charge|new interpreter|still holds all|source effect counted once"}],
8:[{"gate":"@","context":r"native original|denies changed input|no transfer","handoff":r"actual provider token class"},
   {"gate":"@","case04":r"real prompt|full gaps in real prompt|withdrawal prevents former projection"},
   {"gate":"@","context":r"unit and explicit negation|no transfer"}],
9:[{"analytics":r"/clean source-key|independent signed|/scd |/valid_scd |/duplicate |/zero ","scene1":r"RUN-(14|17|18|19|20)"},
   {"analytics":r"/relabeled|/late |equal total","scene1":r"RUN-(18|19|20)"},
   {"analytics":r"/relabeled|/late |equal total","scene1":r"RUN-(18|19|20)"}],
10:[{"engineering-P":".*"},{"engineering-N":".*"},{"engineering-R":".*"}],
11:[{"knowledge":"@","api":r"(list_knowledge|list_sources)/server-denial","handoff":r"disallowed extended fields|no early source effect"},
    {"knowledge":"@","http":r"other-tenant|ungranted-scope","api":r"(list_sources|list_knowledge)/server-denial"},
    {"knowledge":"@","adapter":r"credential reference withdrawn before cache access","api":r"(list_sources|list_knowledge)/server-denial"}],
12:[{"action":"@"},{"action":"@"},{"action":"@"}],
13:[{"recover":"@"},{"recover":"@"},{"recover":"@"}],
14:[{"handoff":r"minimal checkpoint|no global C3|qualified scope|no early source effect|unobserved"},
    {"handoff":r"limited projection|qualified scope|cannot inherit|no global C3|unobserved"},
    {"handoff":r"minimal checkpoint|fresh session resumes|cannot inherit|unobserved"}],
15:[{"knowledge":"@","scene1":r"RUN-21"},{"knowledge":"@"},{"knowledge":"@"}],
16:[{"knowledge":"@"},{"knowledge":"@"},{"knowledge":"@"}],
17:[{"trace":"@"},{"trace":"@"},{"trace":"@"}],
18:[{"scoring":r"all-complete|independent-event-reconciliation|distinct-noncompleted|unobserved-|all-high-risk","repeat":r"independent-event-reconciliation|all-complete"},
    {"scoring":r"defect-|unknown-security|corrupted-cell|partial-no-score|unclassified-refusal"},
    {"scoring":r"defect-|unknown-security|corrupted-cell|unclassified-refusal","repeat":r"unknown-security|independent-event-reconciliation"}]
}
# List only residual coverage with material impact on interpreting the local record.
LIMITS={

(2,"P"):"HTTP metadata reads, adapter handshake and registry compatibility are measured in separate runs; a same-request all-adapter trace is absent.",
(2,"N"):"Scoped authorization and immutable legacy reads are evidenced; the specific forged producer/policy scenario was not executed in this cycle.",
(3,"R"):"Expired historical mapping authority and retained alternatives are measured; an attempted publication with that earlier approval is not in this run.",
(4,"P"):"Overlap blocks and source withdrawal invalidates a context; no single measured transaction records an owner resolving the overlap.",
(7,"N"):"The worker race and discovery deduplication use separate native fixtures.",
(7,"R"):"The concurrent reservation/native read counts and discovery replay use separate native fixtures.",
(9,"P"):"Manager-level hours comparison is supplied. Same-watermark manager/employee mapping, independent manager/day #Processed and production hours, cutoff/discrepancy record and owner reconciliation remain outstanding.",
(10,"P"):"Named enterprise SIT, data/release authority and owner-approved gold are outstanding.",
(10,"N"):"Named enterprise SIT, data/release authority and owner-approved gold are outstanding.",
(10,"R"):"Named enterprise SIT, data/release authority and owner-approved gold are outstanding.",
(11,"P"):"Knowledge/source authorization, ordinary denials and limited handoff are covered. The frozen adversarial transcript over all PEP boundaries is outstanding.",
(11,"N"):"The frozen injection, SSRF, approval forgery, SSE and embedding adversarial matrix is outside this run.",
(11,"R"):"Production-like paged API and SSE cursor revocation are not established by separate native cache/knowledge checks.",
(15,"P"):"The measured native lifecycle and withdrawal are covered; enterprise owner adoption remains pending.",
(16,"P"):"Local publication, retrieval, cache and withdrawal are evidenced; enterprise egress and index-provider scope remain external.",
(16,"N"):"Prior lawful disclosures were not independently inventoried at a real destination.",
(16,"R"):"External disclosure retention relies on real recipient telemetry and custody.",
(17,"P"):"The implemented trace reader verifies the admitted action slice. A deployment-wide guarantee for every assertion requires equivalent adapters for all producer classes.",
(18,"P"):"Two deterministic component runs are compared. Real enterprise holdout, human labels and O costs remain separate."
}

def data(path):
    return json.loads(path.read_bytes())
def digest(path):
    return sha256(path.read_bytes()).hexdigest()
def prove_manifest(path):
    m=data(path)
    entries=m.get("raw",m.get("evidence"))
    if not isinstance(entries,dict) or not entries:
        raise ValueError("Empty native manifest: "+str(path))
    for name,pin in entries.items():
        if digest(path.parent/name)!=pin:
            raise ValueError("Native evidence changed: "+str(path.parent/name))
    return dict(path=path.relative_to(ROOT).as_posix(),sha256=digest(path),verified_files=len(entries))

def build(out,updated=False,final=False):
    sources={}
    def source(alias,path,*,group=None,scene=False):
        path=ROOT/path
        doc=[json.loads(v) for v in path.read_bytes().splitlines()] if path.suffix==".jsonl" else data(path)
        rows=doc[group] if group else doc
        values=[]
        for idx,row in enumerate(rows):
            if not scene and (row.get("passed") is not True or row.get("expected")!=row.get("actual",row.get("observed"))):
                raise ValueError(f"Unreconciled independent assertion {path}:{idx}")
            label=(row["step"]+" / "+row["expected"]) if scene else " / ".join(str(row[k]) for k in ("case","name","test") if row.get(k))
            values.append((idx,label))
        sources[alias]=(path,values)
    proof=[]
    for name in ("analytics","relations","temporal","adapters","budget","context","handoff","scoring"):
        file=BASE/"components"/name/"observations.json"
        log=data(file.with_name("run.json"))
        if digest(file)!=log["saved_sha256"]:raise ValueError(name)
        source("adapter" if name=="adapters" else name,file)
    source("repeat",BASE/"replay/scoring/observations.json")
    if data(sources["scoring"][0])!=data(sources["repeat"][0]):
        raise ValueError("Raw repeated benchmark assertions differ")
    for alias,folder in (("gate","conditional-003"),("gate_other","conditional-003"),("knowledge","knowledge-003"),("trace","trace-002")):
        source(alias,BASE/folder/"checks.json")
    folder=ROOT/"evidence/W12-T05/local-sim-case01-004"
    proof.append(prove_manifest(folder/"manifest.json"));source("scene1",folder/"observations.json",scene=True)
    for alias,loc,name in (("registry","W01-T01/independent-root-001/actual","observations.jsonl"),
                           ("api","W01-T03/independent-core-002/full-fresh","assertions.jsonl"),
                           ("case04","W12-T08/formal-context-v2-001","checks.json"),
                           ("action","W12-A12/readback-independent-root-001/replay/scenario","checks.json"),
                           ("recover","W12-A13/independent-root-002/replay","checks.json")):
        folder=ROOT/"evidence"/loc
        proof.append(prove_manifest(folder/"manifest.json"))
        source(alias,folder/name)
    http=ROOT/"evidence/W01-T02/independent-project-002"
    if digest(http/"observations.jsonl")!=data(http/"review.json")["observations_sha256"]:raise ValueError("HTTP archive mismatch")
    source("http",http/"observations.jsonl")
    eng=ROOT/"evidence/W12-A10/independent-baselines-002/replay"
    proof.append(prove_manifest(eng/"manifest.json"))
    for suf in "PNR":source("engineering-"+suf,eng/("T-AC10-"+suf)/"actual.json",group="checks")
    dedicated={}
    for n in (1,9):
        stem="AC"+str(n).zfill(2)
        base=ROOT/"evidence/isolated-development/20261130/analysis"/(stem+"-003")
        manifest=base/"manifest.json"
        raw=data(manifest)["raw"]
        for key,pin in raw.items():
            path=base/(key+".json")
            if digest(path)!=pin or data(path)["test_id"]!=key:
                raise ValueError("Dedicated original case-to-artifact mismatch")
            dedicated[key]=(path,pin)
        proof.append(dict(path=manifest.relative_to(ROOT).as_posix(),sha256=digest(manifest),verified_files=len(raw)))
    extended={}
    if updated:
        source_version="source-http-003" if final else "source-http-002"
        folder=BASE/source_version
        proof.append(prove_manifest(folder/"manifest.json"))
        for alias,folder in (("source_http",source_version),("steward","steward-001"),("race","conditional-004")):
            source(alias,BASE/folder/"checks.json")
        extended={(2,"P"):"source_http",(3,"R"):"steward",(4,"P"):"steward",(4,"R"):"steward",
                  (7,"N"):"race",(7,"R"):"race",(11,"R"):"source_http"}
        if final:
            source("knowledge_latest",BASE/"knowledge-005/checks.json")
            extended.update({(n,suf):"knowledge_latest" for n in (15,16) for suf in "PNR"})
            independent=data(ROOT/"evidence/isolated-development/20261130/integration/metadata-review-caseflows-002/review.json")
            if independent["failed"] or independent["count"]!=10:raise ValueError("Independent metadata review incomplete")
        trace_review=data(BASE/"trace-review.json")
        if trace_review["after_native_grant_expiry_unknown"]!=2268 or trace_review["authorized_read"]!=trace_review["guest_unknown"]:
            raise ValueError("Missing full claim visibility readback")
    rows=[]
    oracle=data(FROZEN)
    if len(oracle)!=54 or len({r["id"] for r in oracle})!=54:raise ValueError("Frozen case matrix mismatch")
    for r in oracle:
        key=r["id"]; n=int(r["ac_id"][3:]);suf=key[-1]
        observations=[]
        selectors=dict(RULES[n]["PNR".index(suf)])
        if (n,suf) in extended:selectors[extended[n,suf]]="@"
        for alias,pattern in selectors.items():
            path,values=sources[alias]
            expr=re.escape(key)+" /" if pattern=="@" else pattern
            selected=[dict(row=i+1,assertion=s) for i,s in values if re.search(expr,s,re.I)]
            if not selected:raise ValueError((key,alias,expr))
            observations.append(dict(path=path.relative_to(ROOT).as_posix(),sha256=digest(path),observed_rows=selected))
        limitation=LIMITS.get((n,suf))
        if updated and ((n,suf) in extended or (n,suf)==(17,"P") or (n,suf)==(18,"P")):
            limitation=None
        row=dict(id=key,ac=r["ac_id"],title=r["title"],frozen_preconditions=r["preconditions"],frozen_steps=r["steps"],
                 frozen_assertions=r["assertions"],expected_evidence=r["expected_evidence"],sources=observations,
                 status="PARTIAL_LOCAL_EVIDENCE" if limitation else "LOCAL_SCOPED_EVIDENCE",
                 residual=limitation,formal_result=None)
        if final and n in (15,16):
            row["real_environment_obligation"]="Enterprise recipient/index-provider telemetry, retained prior disclosures and final field validation require site access."
        if final and (n,suf) in ((2,"P"),(11,"R")):
            auditor=ROOT/"evidence/isolated-development/20261130/integration/metadata-review-caseflows-002/review.json"
            row["independent_http_review"]=dict(path=auditor.relative_to(ROOT).as_posix(),sha256=digest(auditor),count=10)
        if updated and n==17:
            row["full_trace_cohort"]=dict(path=(BASE/"trace-review.json").relative_to(ROOT).as_posix(),sha256=digest(BASE/"trace-review.json"),
                                          scope="54 frozen cases, all 14 configurations and 3 seeds; source rows plus both advisory model receipts")
        if updated and n==18:
            row["native_matrix_review"]=dict(path=(BASE/"benchmark-readback.json").relative_to(ROOT).as_posix(),sha256=digest(BASE/"benchmark-readback.json"),
                                             scope="Both complete observed runs reconciled including rejected missing and duplicate cells; no enterprise business score")
        if key in dedicated:
            path,pin=dedicated[key]
            measured=data(path)
            if measured["state"]!="observed_local_synthetic" or measured["frozen_assertions"]!=r["assertions"]:
                raise ValueError("Detailed dedicated case and frozen oracle differ")
            row["dedicated_case"]=dict(path=path.relative_to(ROOT).as_posix(),sha256=pin,observed=list(measured["observed"]))
        rows.append(row)
    result=dict(scope="synthetic developer evidence; no gate adoption or enterprise acceptance", frozen_sha256=digest(FROZEN),
                total=len(rows),status_counts=dict(Counter(v["status"] for v in rows)),manifest_reconciliations=proof,rows=rows)
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open("x",encoding="utf8") as f:json.dump(result,f,indent=2,ensure_ascii=False);f.write("\n")
    print(len(rows),result["status_counts"],len(proof))

if __name__=="__main__":
    build(Path(sys.argv[1]).resolve(),any(v in ("--updated","--final") for v in sys.argv[2:]),"--final" in sys.argv[2:])
