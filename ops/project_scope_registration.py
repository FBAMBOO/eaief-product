"""Import an explicitly attributed owner return with its separate, object-bound technical review."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
import errno
import time


@contextmanager
def case_writer(folder):
    name="eaief-case-writer-"+hashlib.sha256(str(folder.resolve()).encode()).hexdigest()+".lock"
    with (Path(tempfile.gettempdir())/name).open("a+b") as handle:
        if os.name=="nt":
            import msvcrt
            # Windows permits this byte-range lock beyond EOF. Initializing the byte would
            # itself collide with a concurrent writer before the retry loop could run.
            handle.seek(0)
            while True:
                try:
                    msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
                    break
                except OSError as error:
                    if error.errno not in (errno.EACCES,errno.EAGAIN,errno.EDEADLK):
                        raise
                    time.sleep(.25)
        else:
            import fcntl
            fcntl.flock(handle,fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name=="nt":
                handle.seek(0);msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
            else:
                fcntl.flock(handle,fcntl.LOCK_UN)


def load_owner_inputs(m, api, *, submit=None):
    """Read immutable local returns. A new return also has to match the current candidate inbox."""
    from incremental_decisions import validate_incremental_decisions
    folder = m.DEST / "owner-inputs"
    items, fingerprints = {}, {}
    paths = [submit] if submit else sorted(folder.glob("*.json"))
    for path in paths:
        if submit:
            names = [Path(name).as_posix() for name in path]
            raw = {name:m.local_bytes(name) for name in names}
            if len(raw)!=3:
                raise ValueError("Provide the response, attributed source and independent review separately")
            envelope = dict(schema="eaief-owner-return-archive-v1", paths=names,
                            documents=[raw[n].decode("utf-8-sig") for n in names],
                            sha256=[m.sha(raw[n]) for n in names])
            # Preserve exact input bytes, including the presence of a UTF-8 BOM.
            envelope["utf8_bom"]=[raw[n].startswith(b"\xef\xbb\xbf") for n in names]
        else:
            envelope=json.loads(path.read_bytes())
        m.check(envelope["schema"]=="eaief-owner-return-archive-v1","Invalid owner return envelope")
        recovered=[(b"\xef\xbb\xbf" if bom else b"")+value.encode("utf8")
                   for bom,value in zip(envelope["utf8_bom"],envelope["documents"],strict=True)]
        pins=[m.sha(raw) for raw in recovered]
        m.check(pins==envelope["sha256"],"Owner return bytes changed")
        blob=m.formatted(envelope)
        name=m.sha(blob)+".json"
        if submit:
            for old_path in folder.glob("*.json"):
                old= json.loads(old_path.read_bytes())
                if old["sha256"]==pins:
                    return load_owner_inputs(m,api)
        response,source,review=map(json.loads,recovered)
        # The validated offline form is distinct from attribution: verify both.
        with tempfile.TemporaryDirectory() as scratch:
            return_path=Path(scratch)/"response.json"
            return_path.write_bytes(recovered[0])
            checked=validate_incremental_decisions(return_path,root=m.ROOT,require_current=bool(submit))
        m.check(checked==response,"Unexpected validation result")
        m.check(source["schema"]=="eaief-owner-incremental-provenance-v1" and
                source["binding"]==response["binding"] and source["response_sha256"]==pins[0] and
                source["authority_id"]==json.loads((m.CASE/"owner-authority.json").read_bytes())["attributed_to"] and
                all(isinstance(source[k],str) and source[k].strip() for k in ("source_reference","statement","role")),
                "Missing attributed project-owner return")
        m.check(review["schema"]=="eaief-owner-incremental-review-v1" and review["binding"]==response["binding"] and
                review["response_sha256"]==pins[0] and review["provenance_sha256"]==pins[1] and
                len({api["identity"](source["authority_id"]),api["identity"](review["producer_id"]),api["identity"](review["reviewer_id"])})==3 and
                review["rows"]=={r["node_id"]:api["fingerprint"](r) for r in response["decisions"]} and
                review["verdict"]=="ACCEPTED","Missing exact independent review of the bounded return")
        dates=[api["timestamp"](s) for s in (response["exported_at"],source["received_at"],review["reviewed_at"])]
        m.check(dates[0]<=dates[1]<=dates[2]<=datetime.now(timezone.utc),"Invalid independent receipt date")
        if submit:
            for old_path in folder.glob("*.json"):
                old=json.loads(old_path.read_bytes())
                old_response,old_source=map(json.loads,old["documents"][:2])
                if api["timestamp"](old_source["received_at"])==dates[1]:
                    old_rows={d["node_id"]:d for d in old_response["decisions"]}
                    m.check(all(d==old_rows.get(d["node_id"],d) for d in response["decisions"]),
                            "Conflicting simultaneous owner decisions")
            folder.mkdir(exist_ok=True)
            path=folder/name
            if not path.exists():
                with path.open("xb") as stream:
                    stream.write(blob)
            m.check(path.read_bytes()==blob,"Changed imported owner return")
        else:
            m.check(path.name==name and path.read_bytes()==blob,"Changed archived owner return")
        fingerprints["owner-inputs/"+name]=m.sha(blob)
        for row in response["decisions"]:
            key=row["node_id"]
            # Multiple returns can record a deferral followed by an explicit decision. Contradictory
            # decisions at the same instant require separate resolution and never become grants.
            if key in items:
                prior=items[key]
                old_time=api["timestamp"](prior[1]["received_at"])
                if old_time==dates[1] and prior[0]!=row:
                    raise ValueError("Conflicting simultaneous owner decisions: "+key)
                if old_time>dates[1]:
                    continue
            items[key]=row,source,review,{"path":"owner-inputs/"+name,"sha256":m.sha(blob)}
    return items,fingerprints


def register(m,api,key,entry,nodes,states,records,binding,write_bytes):
    row,source,opinion,archive=entry
    if row["decision"]!="APPROVE" or states[key]["status"]!="AWAIT_AUTHORITY":
        return
    x="X-"+key[2:]
    r="R-"+key[2:]
    if (row["x_receipt"]!=states[x]["receipt_digest"] or row["r_receipt"]!=states[r]["receipt_digest"]
            or row["subject_sha256"]!=records[r]["subject_sha256"]):
        return
    prev=records[r]
    known=dict(node_id=key,binding=binding,scope_id=nodes[key]["scope_id"],subject_sha256=row["subject_sha256"],
               upstream_receipts={n:states[n]["receipt_digest"] for n in nodes[key]["deps"]},
               scope_claims={n:list(states[n]["grants"]) for n in nodes[key]["deps"] if states[n]["grants"]})
    review=dict(known,producer_id=opinion["producer_id"],reviewer_id=opinion["reviewer_id"],verdict="ACCEPTED",
                raw_sha256=archive["sha256"],reviewed_return=archive,technical_review=row["review_sha256"],
                original_reviewed_at=opinion["reviewed_at"])
    prefix="owner-registrations/"+archive["sha256"]+"/"+key
    marked=write_bytes(prefix+"-review.json",m.formatted(review))
    covered=json.dumps({"adoption":row["operation"],"tested":row["tested"],"limitations":row["limitations"]},
                       ensure_ascii=False,sort_keys=True)
    obj=dict(environment="Project isolated development",tenant="Synthetic fixture in "+row["subject_sha256"],
             site=binding["case_id"]+" local workspace",source=row["subject_path"],account="Local fixture identities in "+row["subject_sha256"],
             adapter=row["scope_id"]+"@"+row["subject_sha256"],operation=covered,adoption_operation=row["operation"],
             version="sha256:"+row["subject_sha256"],tested=row["tested"],limitations=row["limitations"])
    authority=dict(known,decision="APPROVED",authority_id=source["authority_id"],authority_record_id=source["source_reference"],
                   role=source["role"],operations=covered,object_manifest=[obj],expires_at=None,review_sha256=marked["sha256"],
                   attributed_return=archive)
    signed=write_bytes(prefix+"-authority.json",m.formatted(authority))
    timestamp=max([api["timestamp"](opinion["reviewed_at"]),*[api["timestamp"](records[n]["issued_at"])
                   for n in nodes[key]["deps"] if n in records]])
    records[key]=dict(known,authority_id=source["authority_id"],producer_id=opinion["producer_id"],reviewer_id=opinion["reviewer_id"],
                      status="ACCEPTED",issued_at=timestamp.isoformat(),expires_at=None,
                      evidence=dict(subject=prev["evidence"]["subject"],raw=archive,review=marked,authority=signed))
