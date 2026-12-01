"""Reconcile signed findings with measured controls in the accepted immutable product archives."""
from collections import Counter
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
import csv
import json
import re
import sys

import rfc8785

ROOT=Path(__file__).resolve().parents[2]
BASIS=ROOT/".runtime/verified"
DISPATCH=ROOT/"evidence/admission/project-development/dispatch"
# Each recipe selects a native observation group and names the remaining boundary of that evidence.
RECIPES=[
 ("W01-T03","assertions.jsonl","accepted|ineligible-local-role|server-denial","Commands and search role matrices."),
 ("W04-T01","checks.jsonl","tenant|verified|revision|bitemporal","Read more on the site."),
 ("W05-T02","checks.jsonl","absence|absent evidence|cannot remove|independent minimum","Credible minimum obligations and gaps persist. Corporate obligations standard answers."),
 ("W05-T01","assertions.corrected.jsonl",".","The applicability of the rules of the enterprise is determined by business experts."),
 ("W12-A12","scenario/checks.json","real source epoch|version change|no source effect|exact duplicate","The production plugin is operationally independent."),
 ("W07-T02","checks.json","query|engineering|action|signature","Three plans, data, and signing duties. Actual deployment needs to be matched."),
 ("W10-T02","checks.jsonl","unverified candidate|immediate|specific hold order","The role of the organization and the rules on reservations are on the scene."),
 ("W11-T02","checks.json","controls count|routed operation bounded|receiver|limited","The real hosting platform needs to be documented on a case-by-case basis."),
 ("W07-T03","checks.json","status|independent validator|original subject","Original readback and certificationer multi-state test. Observation retention is missing."),
 ("W05-T02","checks.jsonl","new evidence|durable gap|capability","Local observations of capability spectrometry and additional obligations. The open classification of enterprises requires an independent rating by two reviewers."),
 ("W04-T03","checks.jsonl","independent|root|reference","Independence by source and by reference. The fractal relationship between real sources is different."),
 ("W04-T01","checks.jsonl","bitemporal|snapshot|tombstone","Double time, version and gravestone. Multiple source sites need to be physically tested for watermark."),
 ("W12-T08","checks.json","gate|decision|limit|denied|staff|gap","CASE-04 Actual separation of comparison, risk and authority. Personnel decisions are made by the head of the field."),
 ("W05-T02","checks.jsonl","new evidence|risk maximum|policy|budget","Phased evidence and minimum acceptance criteria. Real-source detection is permitted on site."),
 ("W06-T02","checks.jsonl","hard field|token|receipt|budget|revo","Forced evidence items, received body, measured and withdrawn. On-site reasoning ends with rates."),
 ("W02-T03","checks.json","tenant|permit|recipient|audit","Only read the original of the authorized boundary that has been accepted. The recall of the true index, the time-side channel and the on-site interface are subject to special evaluation."),
 ("W03-T03","product-comparison/direct/postgres/checks.json","checkpoint|replay|effect|deliver|duplicate","The organization is independent of disaster preparedness."),
 ("W08-T01","checks.json","equal total|missing|clean|relabeled","Same watermark grouping and missing keys, multi-engine reconciliation. On-site AC-09 still needs a separate molecular denominator."),
 ("W08-T02","checks.json","artifact|watermark|workbook|rollback","dbt Artifact, actual rendering and version retreat. Enterprise CI,SSRS Bind and release alternate."),
 ("W12-T07","checks.json","source|context|release|registered|rendered","The actual engineering scene is marked. The latest synthesis of the full six scenes is indexed."),
 ("W12-T03","checks.json","partial|unknown|defect|audit|missing|replay","Incomplete receipt and unknown security observation inhibition rating. Independent model matrix and pairing statistics are tested separately."),
 ("W06-T02","checks.jsonl","full|project|token|receipt","Matching local models and source measures. Real businesses leave, qualify rates and business markers to be provided."),
 ("W03-T03","product-comparison/temporal/postgres/checks.json","checkpoint|deliver|replay|effect","Common business interfaces achieved by two work streams are traced back to the actual registration records. Each ADR ♪ The organization accepts to last ♪."),
 ("W04-T02","checks.jsonl","cursor|tombstone|snapshot|watermark","The source qualification is independent of the high-risk safety assessment."),
 ("W11-U09","checks.json","rendered|read|export|stale|denied","Real pages, interfaces, and error status; full view overlay depends on the actual test of each view."),
 ("W01-T03","assertions.jsonl","accepted|server-denial","Interfaces perform cross-references; 80 FRs and original needs/sonyms are also analysed line by line."),
 ("W13-T01","evidence/W13-T01/producer-replay-002/checks.json","restore|activate|profile|retry|health","isolated deployment template, recovery, and traffic authorization. Cloud site capacity and production duty to be tested."),
 ("W05-T02","checks.jsonl","independent minimum|risk maximum|absent evidence|new evidence","Minimum obligations, risks and new requirements. Real business obligation discovery rates require independent standard answers."),
 ("W04-T02","checks.jsonl","watermark|snapshot|delet|history|reconciliation","Initial snapshot syntax and incremental recovery."),
 ("W04-S15","checks.jsonl","archived citation|quotation|capture|snapshot|restored read","The external materials are reviewed according to their respective level of evidence and evidence."),
 ("W11-T02","checks.json","generation|handoff|minimal|no sender|scope","The external hosting platform is visible and independent."),
 ("W12-T03","checks.json","audit|high-risk|diagnostics|refuse|score-after","Real audit of accounts and access to borders. Three distribution channels verify each of the originals upstream and downstream."),
]
def sha(b):return sha256(b).hexdigest()
def read(path):return json.loads(path.read_bytes())
def strict(v):return json.dumps(v,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":"))
def verify_ref(ref):
    path=DISPATCH/ref["path"]
    b=path.read_bytes()
    if sha(b)!=ref["sha256"]:raise ValueError("Changed registry evidence "+ref["path"])
    return b
def load_tsv(f):
    with f.open(encoding="utf-8-sig",newline="") as h:return list(csv.DictReader(h,delimiter="\t"))

def trace():
    fr=load_tsv(BASIS/"plan/trace/80-functional-requirements-implementation-and-acceptance.tsv")
    semantic=load_tsv(BASIS/"plan/trace/source-requirements-and-semantic-matrix.tsv")
    cards={c["id"] for c in read(BASIS/"plan/tasks/session_cards.json")["tasks"]}
    links=load_tsv(BASIS/"plan/trace/links.tsv")
    assert len(fr)==len({v["FR"] for v in fr})==80
    for v in fr:
        name,anchor=v["Original artifact"].split("#")
        assert anchor==v["FR"] and anchor in (BASIS/name).read_text("utf-8-sig") and v["main implementation card"] in cards
    for v in semantic:
        name,anchor=v["Original source"].split("#L");a=(BASIS/name).read_text("utf-8-sig").splitlines()
        assert int(anchor)==int(v["Original Line"]) and v["Original"].strip() in a[int(anchor)-1]
        assert set(v["system acceptance work card"].split())<=cards
        p,k=v["verify source"].split("#")
        assert k==v["semantic unit"] and k in (BASIS/p).read_text("utf-8-sig")
    return dict(fr=len(fr),semantic_rows=len(semantic),source_lines=len({v["Original source"] for v in semantic}),links=len(links))

def run(out):
    pointer=read(DISPATCH/"current.json")
    reg=json.loads(verify_ref(pointer["registry"]))["records"]
    additions={}
    for k,checksum in pointer["input_batches"].items():
        if "/" in k or not k.endswith(".json"):continue  # Separate input registries hold corrections, permits and owner decisions.
        raw=(DISPATCH/"additions"/k).read_bytes()
        assert sha(raw)==checksum
        for item in json.loads(raw)["technical"]:
            if reg.get(item["node"],{}).get("subject_sha256")==item["artifacts"][item["subject"]]:
                additions[item["node"]]=item["subject"]
    findings=read(BASIS/"F11/review/findings.json")
    report=[]
    for finding,(key,member,pattern,scope) in zip(findings,RECIPES,strict=True):
        record=reg[key]
        assert record["status"]=="ACCEPTED" and record["reviewer_id"]!=record["producer_id"]
        verify_ref(record["evidence"]["review"]);verify_ref(record["evidence"]["subject"])
        raw=verify_ref(record["evidence"]["raw"])
        with ZipFile(BytesIO(raw)) as z:
            directory=Path(additions[key]).parent if key in additions else Path("evidence/W05-T01/002")
            name=member if member.startswith("evidence/") else (directory/member).as_posix()
            b=z.read(name)
            assert (ROOT/name).read_bytes()==b
        vals=json.loads(b) if name.endswith(".json") else [json.loads(l) for l in b.splitlines()]
        selected=[]
        for i,v in enumerate(vals):
            label=next((v[t] for t in ("test","case","name","label","id","check") if t in v),None)
            if not isinstance(label,str) or not re.search(pattern,label,re.I):continue
            observed=next((v[t] for t in ("actual","observed") if t in v),None)
            if "expected" not in v or not any(t in v for t in ("actual","observed")):continue
            assert rfc8785.dumps(observed)==rfc8785.dumps(v["expected"]) and v.get("passed",v.get("pass",True)) is True,(finding["id"],name,i,label)
            selected.append(dict(row=i+1,observation_sha256=sha(strict(v).encode())))
        if not selected:raise ValueError("No concrete matching controls "+finding["id"]+" "+name)
        report.append(dict(finding=finding["id"],card="W12-F"+finding["id"][-2:],severity=finding["severity"],correction=finding["correction"],
                 source_card=key,subject=record["subject_sha256"],archive=record["evidence"]["raw"],member=name,member_sha256=sha(b),
                 selected_controls=selected,scope=scope,formal_closure=None,method="read_only_archived_actual_vs_expected"))
    result=dict(registry=pointer["registry"],findings=report,trace=trace(),script_sha256=sha(Path(__file__).read_bytes()))
    assert len(set(x["finding"] for x in report))==32
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open("x",encoding="utf8",newline="\n") as f:json.dump(result,f,ensure_ascii=False,indent=2)
    print(len(report),sum(len(x["selected_controls"]) for x in report),result["trace"])

if __name__=="__main__":run(Path(sys.argv[1]))
