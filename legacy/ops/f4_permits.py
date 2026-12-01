"""Validate an explicit isolated F4 permit decision against its exact current candidate and source."""
import argparse
import base64
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from f4_materials import bounded_read,catalog,require
from check_confirmation import check_shape,decode
from incremental_decisions import fingerprint,read_reference
from f4_preparation import build_f4_catalog


SCHEMA="eaief-f4-isolated-permit-decisions-v1"


def instant(text):
    require(isinstance(text,str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)",text),"UTC time to be used")
    return datetime.fromisoformat(text.replace("Z","+00:00"))


def validate(raw,definitions,*,now=None):
    now=now or datetime.now(timezone.utc)
    doc=decode(raw)
    check_shape(doc,{"schema","packet_sha256","dag_sha256","exported_at","decisions"},"Test Permission Response")
    require(doc["schema"]==SCHEMA and all(doc[k]==definitions[k] for k in ("dag_sha256","packet_sha256")),"Format, taskchart or Fixed Directory does not match")
    require(instant(doc["exported_at"])<=now,"Date of reply in future")
    check={row["node_id"]:row for row in definitions["items"]}
    rows=doc["decisions"]
    require(isinstance(rows,list) and 1<=len(rows)<=len(check),"lack of item-by-item decision")
    seen=set()
    for answer in rows:
        check_shape(answer,{"node_id","scope_id","definition_sha256","target_sha256","target","decision","window_start","window_end"},"Test Decision")
        key=answer["node_id"]
        require(isinstance(key,str) and key in check and key not in seen,"Unknown or repeated test object")
        seen.add(key)
        row=check[key]
        offer=row["permit_offer"]
        require(offer["eligible"] and all(answer[k]==row[k] for k in ("scope_id","definition_sha256")),"The object has not yet acquired the capability to decide on isolation candidates")
        require(answer["target_sha256"]==offer["target_sha256"]==fingerprint(answer["target"]) and
                fingerprint(offer["target"])==fingerprint(answer["target"]),"Candidate builder, standard answer, data or main scope changed")
        decision=answer["decision"]
        require(decision in ("APPROVE","DEFER","RETURN"),"Unknown decision")
        if decision=="APPROVE":
            a,b=instant(answer["window_start"]),instant(answer["window_end"])
            require(a<b and b>now,"Permission no valid time window")
        else:
            require(answer["window_start"] is None and answer["window_end"] is None,"Suspended/reverted window not issued")
    return doc


def check_attribution(response,source_raw,review_raw,now):
    doc=decode(response)
    source=decode(source_raw)
    review=decode(review_raw)
    digest=lambda raw:sha256(raw).hexdigest()
    binding=doc["decisions"][0]["target"]["binding"]
    check_shape(source,{"schema","binding","authority_id","role","source_reference","recorded_by","received_at","response_sha256"},"Source verification")
    check_shape(review,{"schema","binding","producer_id","reviewer_id","reviewed_at","response_sha256","provenance_sha256","verdict","rows"},"Independent verification")
    require(source["schema"]=="eaief-f4-permit-provenance-v1" and review["schema"]=="eaief-f4-permit-review-v1","Unconformity between source or independent opinion agreements")
    require(source["binding"]==review["binding"]==binding and all(r["target"]["binding"]==binding for r in doc["decisions"]),"Cross-development case")
    require(digest(response)==source["response_sha256"]==review["response_sha256"] and
            digest(source_raw)==review["provenance_sha256"],"Original response or independent review")
    require(review["verdict"]=="ACCEPTED" and review["rows"]=={r["node_id"]:fingerprint(r) for r in doc["decisions"]},"Independent audit not fully covered by article-by-article decisions")
    ids=[source["authority_id"],source["recorded_by"],review["reviewer_id"]]
    require(all(isinstance(v,str) and v.strip() for v in [*ids,source["source_reference"],source["role"]]) and
            len({v.strip().casefold() for v in ids})==3 and review["producer_id"]==source["recorded_by"],"Approval, reception, independent verification. Identity must be independently recoverable.")
    require(instant(doc["exported_at"])<=instant(source["received_at"])<=instant(review["reviewed_at"])<=now,"Response, receipt, independent review Unsequence of time")
    return doc,source,review


def load_inputs(m,api,*,submit=None,now=None):
    """Keep intact returns and independently reviewed source evidence; validate against the original registry."""
    now=now or datetime.now(timezone.utc)
    directory=m.DEST/"permit-inputs"
    docs=[(p,p.read_bytes()) for p in sorted(directory.glob("*.json"))]
    pointer=decode((m.DEST/"current.json").read_bytes())
    pending=None
    if submit:
        raws=[bounded_read(Path(p)) for p in submit]
        new_sha=[m.sha(r) for r in raws]
        existing=next((p for p,b in docs if decode(b).get("hashes")==new_sha),None)
        if existing is None:
            response=decode(raws[0])
            validate(raws[0],build_f4_catalog(m.ROOT,response["dag_sha256"]),now=now)
            pending=m.formatted(dict(schema="eaief-f4-permit-archive-v1",registry=pointer["registry"],hashes=new_sha,
                                     originals=[base64.b64encode(r).decode("ascii") for r in raws]))
            docs.append((directory/(m.sha(pending)+".json"),pending))
    rows,generations,instants={},{},{}
    for path,raw in docs:
        env=decode(raw)
        require(path.name==m.sha(raw)+".json" and env["schema"]=="eaief-f4-permit-archive-v1","F4 receipt path or original change")
        originals=[base64.b64decode(value,validate=True) for value in env["originals"]]
        require(len(originals)==3 and env["hashes"]==[m.sha(r) for r in originals],"F4 receipt three originals did not match")
        response,source,review=check_attribution(*originals,now)
        stamp=instant(source["received_at"])
        registry=read_reference(m.DEST,env["registry"],r"progress-[a-f0-9]{64}\.json")
        require(source["binding"]==pointer["binding"]==registry["binding"],"F4 Original Development Error")
        definitions=build_f4_catalog(m.ROOT,response["dag_sha256"],registry_ref=env["registry"],at=stamp)
        validate(originals[0],definitions,now=stamp)
        principals=set()
        for k,r in registry["records"].items():
            if not re.fullmatch(r"S-A\d{2}|S-SCOPE-W\d{2}-[A-Z]\d{2}",k) or k.startswith("S-SCOPE-W12-") and k!="S-SCOPE-W12-T03":
                continue
            if "authority" in r.get("evidence",{}):
                auth=r["evidence"]["authority"]
                location=(m.DEST/auth["path"]).resolve()
                require(location.is_relative_to(m.DEST.resolve()) and m.sha(location.read_bytes())==auth["sha256"],"Change in source of project authorization")
                grant=decode(location.read_bytes())
                principals.add((api["identity"](grant["authority_id"]),api["identity"](grant["role"])))
        require((api["identity"](source["authority_id"]),api["identity"](source["role"])) in principals,"The issuer or role was not tied to the person in charge of the project in this case")
        key_ref=dict(path="permit-inputs/"+path.name,sha256=m.sha(raw))
        generations[key_ref["path"]]=key_ref["sha256"]
        for row in response["decisions"]:
            key=row["node_id"]
            choice=(key,stamp)
            if choice in instants:
                require(instants[choice]==fingerprint(row),"At the same time, there were conflicting test decisions.")
            instants[choice]=fingerprint(row)
            if key not in rows or stamp>rows[key][0]:
                rows[key]=(stamp,row,source,review,key_ref)
    if pending is not None:
        directory.mkdir(parents=True,exist_ok=True)
        with (directory/(m.sha(pending)+".json")).open("xb") as handle:
            handle.write(pending)
    return rows,generations


def window_state(row,now):
    if row["decision"]!="APPROVE":return row["decision"]
    if now<instant(row["window_start"]):return "SCHEDULED"
    return "ACTIVE" if now<instant(row["window_end"]) else "EXPIRED"


def register(m,api,entry,key,nodes,states,records,binding,write_bytes,now,product_pins):
    _,row,source,review,raw=entry
    if window_state(row,now)!="ACTIVE" or states[key]["status"]!="AWAIT_AUTHORITY":return
    target=row["target"]
    if any(product_pins.get(n)!=v for n,v in target["product_subjects"].items()):return
    packed=json.dumps(target,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()
    require(m.sha(packed)==row["target_sha256"] and target["binding"]==binding,"F4 Entry into force object changed")
    prefix="permit-registrations/"+raw["sha256"]+"/"+key
    obj=dict(target["manifest"],version="sha256:"+row["target_sha256"],window_start=row["window_start"],window_end=row["window_end"])
    known=dict(node_id=key,binding=binding,scope_id=nodes[key]["scope_id"],subject_sha256=row["target_sha256"],
               upstream_receipts={n:states[n]["receipt_digest"] for n in nodes[key]["deps"]},
               scope_claims={n:list(states[n]["grants"]) for n in nodes[key]["deps"] if states[n]["grants"]})
    opinion=dict(known,producer_id=review["producer_id"],reviewer_id=review["reviewer_id"],verdict="ACCEPTED",
                 raw_sha256=raw["sha256"],reviewed_at=review["reviewed_at"],decision_sha256=fingerprint(row))
    evidence=dict(subject=write_bytes(prefix+"-target.json",packed),raw=raw,review=write_bytes(prefix+"-review.json",m.formatted(opinion)))
    grant=dict(known,decision="APPROVED",role=source["role"],authority_id=source["authority_id"],authority_record_id=source["source_reference"],
               operations=obj["operation"],object_manifest=[obj],expires_at=row["window_end"],review_sha256=evidence["review"]["sha256"])
    evidence["authority"]=write_bytes(prefix+"-authority.json",m.formatted(grant))
    records[key]=dict(known,producer_id=review["producer_id"],reviewer_id=review["reviewer_id"],authority_id=source["authority_id"],
                      status="ACCEPTED",issued_at=max(instant(review["reviewed_at"]),instant(row["window_start"])).isoformat(),
                      expires_at=row["window_end"],evidence=evidence)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("response",type=Path)
    parser.add_argument("--provenance",type=Path)
    parser.add_argument("--review",type=Path)
    args=parser.parse_args()
    if bool(args.provenance)!=bool(args.review):parser.error("Source verification and independent advice to be provided simultaneously")
    raw=bounded_read(args.response)
    doc=validate(raw,catalog())
    if args.provenance:check_attribution(raw,bounded_read(args.provenance),bounded_read(args.review),datetime.now(timezone.utc))
    print(json.dumps({"schema":doc["schema"],"objects":len(doc["decisions"]),"provenance_checked":bool(args.provenance),
                      "registered":False},ensure_ascii=False))
