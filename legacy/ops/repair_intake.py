"""Register independently checked owner decisions against the original product-remediation packet."""
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile

from check_confirmation import decode
from project_dispatch import ROOT, CASE, DEST, check, sha, formatted
from incremental_decisions import read_reference
from project_scope_registration import case_writer

RECEIPTS = CASE / "f4-remediation/decisions"


def checked_file(ref, root):
    path = (ROOT / ref["path"]).resolve()
    check(path.is_relative_to(root.resolve()) and path.is_file(), "Original is not in the specified directory")
    raw = path.read_bytes()
    check(sha(raw) == ref["sha256"], "register reference original document discrepancy")
    return raw


def stamp(value):
    result = datetime.fromisoformat(value.replace("Z","+00:00"))
    check(result.tzinfo is not None, "Lack of time zone for registration")
    return result


def inspect(record, packet):
    original = CASE/"returns"
    files = {key:checked_file(record[key], original) for key in ("response","source","review")}
    answer, source, review = [decode(files[k]) for k in ("response","source","review")]
    digest = sha(files["response"])
    registry = read_reference(DEST, record["registry"], r"progress-[a-f0-9]{64}\.json")
    check(registry["binding"] == packet["binding"] == source["binding"] and
          answer["dag_sha256"] == packet["dag_sha256"] == registry["dag_sha256"] and
          source["packet_sha256"] == answer["packet_sha256"] == packet["packet_sha256"],
          "Approved projects, task charts or approvals")
    check(answer["schema"] == "eaief-isolated-remediation-decisions-v1" and
          source["schema"] == "eaief-remediation-intake-provenance-v1" and
          review["schema"] == "eaief-remediation-intake-review-v1" and
          record["schema"] == "eaief-registered-remediation-decisions-v1", "The original format did not match.")
    source_folder = (ROOT/record["source"]["path"]).parent
    if "source_zip_sha256" in source:
        source_archive = source_folder/"source.zip"
        check(sha(source_archive.read_bytes()) == source["source_zip_sha256"], "Original package submitted by user changed")
        with ZipFile(source_archive) as archive:
            check(archive.namelist().count(source["member"]) == 1 and archive.read(source["member"]) == files["response"],
                  "Authorizing returns is different from original compression packages")
    else:
        from decision_bundle import original_form
        submitted = (source_folder/"submitted.json").read_bytes()
        check(sha(submitted)==source["submitted_sha256"] and
              original_form(submitted,answer["schema"])==files["response"], "Fixes Remittances differ from JSON original submissions")
    check(source["response_sha256"] == review["response_sha256"] == digest and
          review["provenance_sha256"] == sha(files["source"]) and review["verdict"] == "ACCEPTED",
          "Independent audit not bound to the same collection decision")
    people=[source["authority_id"],source["recorded_by"],review["reviewer_id"]]
    check(review["producer_id"]==source["recorded_by"] and all(isinstance(p,str) and p.strip() for p in people)
          and len({p.strip().casefold() for p in people})==3 and bool(source["source_reference"]), "The incoming duties are not independent.")
    check(stamp(answer["exported_at"]) <= stamp(source["received_at"]) <= stamp(review["reviewed_at"]) <= datetime.now(timezone.utc),
          "Amendments Responses, admissibility and independent review inconsistent with time order")
    items = {i["node_id"]:i for i in packet["items"]}
    rows = answer["decisions"]
    check(0<len(rows)<=len(items) and len({r["node_id"] for r in rows})==len(rows)
          and review["rows"]=={r["node_id"]:r["target_sha256"] for r in rows}, "Amendment Item by Item Independent Audit Incomplete")
    for row in rows:
        key = row["node_id"]
        item = items[key]
        failed = registry["records"][key]
        old_grant = registry["records"]["S-SCOPE-"+key]
        auth_ref=old_grant["evidence"]["authority"]
        grant=decode(checked_file(dict(path=(DEST/auth_ref["path"]).relative_to(ROOT).as_posix(),sha256=auth_ref["sha256"]),DEST))
        check(grant["authority_id"]==source["authority_id"] and grant["role"]==source["role"] and
              old_grant["subject_sha256"]==item["existing_permit"] and failed["subject_sha256"]==item["failed_subject"] and
              failed["status"] in ("REWORK","INCONCLUSIVE"), "The original build, responsible or modified basis does not match")
        check(row["target_sha256"]==item["target_sha256"] and row["decision"] in ("APPROVE","DEFER","RETURN"),
              "Amendment Object or Decision Not Conform")
    return answer, source


def decisions(packet):
    result={}
    for file in sorted(RECEIPTS.glob("*.json")):
        raw=file.read_bytes()
        check(file.stem==sha(raw), "We've got a different location on the receipt.")
        record=decode(raw)
        bound=decode(checked_file(record["source"],CASE/"returns"))["packet_sha256"]
        if bound!=packet["packet_sha256"]:
            continue
        answer, source=inspect(record,packet)
        for row in answer["decisions"]:
            key=row["node_id"]
            data=dict(decision=row["decision"],target_sha256=row["target_sha256"],received_at=source["received_at"],
                      receipt_sha256=file.stem,response_sha256=record["response"]["sha256"])
            if key not in result or stamp(data["received_at"])>stamp(result[key]["received_at"]):
                result[key]=data
            elif stamp(data["received_at"])==stamp(result[key]["received_at"]):
                check(data==result[key], "There's a difference at the same time.")
    return result


def register(folder):
    from f4_repairs import load_packet, validate
    folder=Path(folder).resolve()
    check(folder.is_relative_to((CASE/"returns").resolve()), "To be registered from the received directory")
    with case_writer(DEST):
        packet=load_packet(decode((folder/"repair-response.json").read_bytes())["packet_sha256"])
        record=dict(schema="eaief-registered-remediation-decisions-v1",registry=decode((DEST/"current.json").read_bytes())["registry"])
        for key,name in [("response","repair-response.json"),("source","provenance.json"),("review","repair-review.json")]:
            file=folder/name
            record[key]=dict(path=file.relative_to(ROOT).as_posix(),sha256=sha(file.read_bytes()))
        for existing in RECEIPTS.glob("*.json"):
            old=decode(existing.read_bytes())
            if all(old[k]==record[k] for k in ("response","source","review")):
                inspect(old,packet)
                return existing
        validate((folder/"repair-response.json").read_bytes())
        inspect(record,packet)
        raw=formatted(record)
        dest=RECEIPTS/(sha(raw)+".json")
        RECEIPTS.mkdir(parents=True,exist_ok=True)
        with dest.open("xb") as stream:
            stream.write(raw)
        return dest
