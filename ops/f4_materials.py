"""Verify and preserve offline F4 test-preparation material without granting permissions."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

OPS = Path(__file__).resolve().parent
ROOT = OPS.parent
sys.path.insert(0, str(OPS))
from check_confirmation import MAX_BYTES, MINUTE, STAMP, check_calendar, check_shape, check_string, decode
from f4_preparation import MATERIAL_FIELDS, MATERIAL_STATUSES, TARGET_MODES, build_f4_catalog
from project_scope_registration import case_writer

SCHEMA = "eaief-test-permit-preparation-v1"
STORE = ROOT / "evidence/admission/f4-materials"
HEX = re.compile(r"[a-f0-9]{64}")
SECRET = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:password|access_token|client_secret|sharedaccesssignature)\s*=\s*\S|\bBearer\s+[^\s]{12,}", re.I)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def hashfile(path):
    with path.open("rb") as stream:
        h = sha256()
        while chunk := stream.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def write_json(path, data):
    path.write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf8"))


def bounded_read(path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    require(len(raw) <= MAX_BYTES, "response document exceeds 8 MiB")
    return raw


def catalog(root=ROOT):
    dag = decode((root / "evidence/admission/requests.json").read_bytes())["dag_sha256"]
    return build_f4_catalog(root, dag)


def validate(raw, definitions):
    require(len(raw) <= MAX_BYTES, "response document exceeds 8 MiB")
    doc = decode(raw)
    require(isinstance(doc, dict), "The answer should be a JSON object")
    schema = doc.get("schema")
    if schema == "eaief-human-responses-v1":
        raise ValueError("This is the original 56 Reply, please ops/check_confirmation.py Verification")
    if schema == "eaief-owner-incremental-decisions-v1":
        raise ValueError("This is an incremental development decision. Please ops/incremental_decisions.py Verification")
    require(schema == SCHEMA, "Response format does not match F4 test preparation form")
    check_shape(doc, {"schema","dag_sha256","packet_sha256","exported_at","effectiveness","entries"}, "Response")
    require(doc["effectiveness"] == "MATERIALS_ONLY", "Only test preparation material received")
    for name in ("dag_sha256","packet_sha256"):
        require(doc[name] == definitions[name], f"Frozen directory binding does not match {name}")
    check_calendar(doc["exported_at"], STAMP, "exported_at")
    items = {row["node_id"]:row for row in definitions["items"]}
    rows = doc["entries"]
    require(isinstance(rows, list) and 1 <= len(rows) <= len(items), "Fill in at least one freezer")
    seen = set()
    summary = []
    for entry in rows:
        check_shape(entry, {"node_id","scope_id","definition_sha256","material"}, "Matters")
        key = entry["node_id"]
        require(isinstance(key, str) and key in items and key not in seen, "Matters unknown or repeated")
        seen.add(key)
        require(all(entry[k] == items[key][k] for k in ("scope_id","definition_sha256")), f"{key} Freezing operation binding changed")
        material = entry["material"]
        require(isinstance(material, dict) and bool(material) and set(material) <= set(MATERIAL_FIELDS), f"{key} Missing or invalid material field")
        for name, value in material.items():
            require(bool(check_string(value, f"{key}.{name}")), f"{key}.{name} Content is empty")
            require(not SECRET.search(value), f"{key}.{name} Accept only the controlled index, remove the certificate")
        if "status" in material:
            require(material["status"] in MATERIAL_STATUSES, f"{key} Preparation status invalid")
        if "target_mode" in material:
            require(material["target_mode"] in TARGET_MODES, f"{key} Use environments are not effective")
        if "subject_sha256" in material:
            require(HEX.fullmatch(material["subject_sha256"]), f"{key} Object summary should be 64 Decimal hexadecimal")
        for name in ("window_start","window_end"):
            if name in material:
                check_calendar(material[name], MINUTE, key+"."+name)
        if "window_start" in material and "window_end" in material:
            require(material["window_start"] < material["window_end"], f"{key} Window end time must be later than start time")
        summary.append(dict(node_id=key,scope_id=entry["scope_id"],definition_sha256=entry["definition_sha256"],
                            submitted_fields=sorted(material),reported_status=material.get("status")))
    return dict(response_sha256=sha256(raw).hexdigest(),packet_sha256=doc["packet_sha256"],dag_sha256=doc["dag_sha256"],
                exported_at=doc["exported_at"],items=summary,effectiveness="MATERIALS_ONLY",
                authority_verified=False,permission_grants=0,stage_acceptances=0)


def record(raw, definitions, store, attachments=()):
    arg = validate(raw, definitions)
    submitted = {item["node_id"] for item in arg["items"]}
    for key, path in attachments:
        path = Path(path)
        require(key in submitted and path.is_file(), "The attachment must be the original local version of the answer to the completed question. ]")
        name = path.name.lower()
        require(not (name==".env" or name.startswith(".env.") or path.suffix.lower() in {".dpapi",".pfx",".p12",".key"}),
                "The document cannot be recorded as an attachment. Please provide a controlled index")
    store.parent.mkdir(parents=True, exist_ok=True)
    target = store / arg["response_sha256"]
    with TemporaryDirectory(prefix="f4-materials-", dir=store.parent) as temp, case_writer(store):
        index = read_index(store)
        prior = index.get(target.name)
        scratch = Path(temp) / "response"
        scratch.mkdir()
        (scratch / "response.json").write_bytes(raw)
        write_json(scratch/"receipt.json", arg)
        batch = None
        if attachments:
            staged = Path(temp)/"attached"
            staged.mkdir()
            members = []
            for i, (key, path) in enumerate(attachments):
                path = Path(path)
                copy = staged/f"input-{i}"
                shutil.copyfile(path,copy)
                h = hashfile(copy)
                destination = staged/h
                if destination.exists():
                    copy.unlink()
                else:
                    copy.rename(destination)
                members.append(dict(node_id=key,original_name=path.name,sha256=h,bytes=destination.stat().st_size))
            unique = {(r["node_id"],r["original_name"],r["sha256"]):r for r in members}
            manifest = dict(response_sha256=arg["response_sha256"],files=[unique[k] for k in sorted(unique)])
            write_json(staged/"manifest.json",manifest)
            batch = hashfile(staged/"manifest.json")
            (scratch/"attachments").mkdir()
            staged.rename(scratch/"attachments"/batch)
        created = not target.exists()
        store.mkdir(exist_ok=True)
        if created:
            require(prior is None, "Original Record Exists, Original Reply Directory Missing")
            scratch.rename(target)
        else:
            present = set(verify_response(target, definitions))
            known = set(prior["attachment_manifests"]) if prior else set()
            require(known <= present <= known | ({batch} if batch else set()), "Inconsistencies between the attachment table of contents and in-receipt index")
            require((target/"response.json").read_bytes()==raw, "The original did not match the submission bytes")
            if prior:
                require(hashfile(target/"receipt.json")==prior["receipt_sha256"], "Register a bytes change")
            if batch and not (target/"attachments"/batch).exists():
                (target/"attachments").mkdir(exist_ok=True)
                (scratch/"attachments"/batch).rename(target/"attachments"/batch)
        files = verify_response(target, definitions)
        entry = dict(received_at=prior["received_at"] if prior else datetime.now(timezone.utc).isoformat(),
                     attachment_manifests=files, receipt_sha256=hashfile(target/"receipt.json"))
        if prior != entry:
            index[target.name] = entry
            new_index = Path(temp)/"index.json"
            write_json(new_index, index)
            os.replace(new_index,store/"index.json")
    return dict(arg,created=prior is None,**entry)


def read_index(store):
    path = store/"index.json"
    if not path.exists():
        return {}
    index = decode(path.read_bytes())
    require(isinstance(index,dict), "Incoming indexing format is not consistent")
    for key, entry in index.items():
        require(HEX.fullmatch(key), "Incoming index contains unknown reply")
        check_shape(entry,{"received_at","attachment_manifests","receipt_sha256"},"Index Entry")
        check_calendar(entry["received_at"],STAMP,"received_at")
        require(isinstance(entry["receipt_sha256"],str) and HEX.fullmatch(entry["receipt_sha256"]), "Incoming index summary not consistent")
        manifests = entry["attachment_manifests"]
        require(isinstance(manifests,list) and all(isinstance(x,str) and HEX.fullmatch(x) for x in manifests)
                and manifests==sorted(set(manifests)), "Incoming Index Attachment List Error")
    return index


def verify_response(folder, definitions):
    raw = bounded_read(folder/"response.json")
    summary = validate(raw,definitions)
    require(folder.name == summary["response_sha256"] and decode((folder/"receipt.json").read_bytes())==summary,
            "Original response or record change")
    require({p.name for p in folder.iterdir()} <= {"response.json","receipt.json","attachments"}, "Records contain unregistered documents")
    files = []
    included = {r["node_id"] for r in summary["items"]}
    batches = folder/"attachments"
    if batches.exists():
        for batch in sorted(batches.iterdir()):
            manifest_path = batch/"manifest.json"
            require(batch.is_dir() and HEX.fullmatch(batch.name) and hashfile(manifest_path)==batch.name, "The Annex List Summary does not match")
            manifest = decode(manifest_path.read_bytes())
            require(manifest["response_sha256"]==folder.name and bool(manifest["files"]), "The list of annexes does not correspond to the reply")
            expected = {"manifest.json"}
            for row in manifest["files"]:
                h = row["sha256"]
                require(isinstance(h,str) and HEX.fullmatch(h) and row["node_id"] in included, "Attachments not registered")
                blob = batch/h
                require(blob.is_file() and blob.stat().st_size==row["bytes"] and hashfile(blob)==h,"Byte change in the original annexes")
                expected.add(h)
            require(expected=={p.name for p in batch.iterdir()}, "The list of annexes does not match the table of contents bytes")
            files.append(batch.name)
    return files


def verify_store(store,definitions):
    with case_writer(store):
        index = read_index(store)
        folders = sorted(p for p in store.iterdir() if p.name!="index.json") if store.exists() else []
        require({f.name for f in folders}==set(index), "Inconsistencies between in-receipt index and original directory")
        attachments = 0
        for folder in folders:
            require(folder.is_dir() and HEX.fullmatch(folder.name), "File archive contains unknown entries")
            files = verify_response(folder,definitions)
            require(files==index[folder.name]["attachment_manifests"] and
                    hashfile(folder/"receipt.json")==index[folder.name]["receipt_sha256"], "Recording change in receipt or attachment batch")
            attachments += len(files)
        return dict(responses=len(folders),attachment_sets=attachments,
                    authority_verified=False,permission_grants=0,stage_acceptances=0)


def main():
    ap = argparse.ArgumentParser(description="Receipt of F4 test preparation materials and clearly supplied originals")
    commands = ap.add_subparsers(dest="command",required=True)
    for name in ("check","record"):
        cmd = commands.add_parser(name)
        cmd.add_argument("response",type=Path)
        if name=="record":
            cmd.add_argument("--attachment",nargs=2,action="append",default=[],metavar=("NODE","FILE"),
                             help="Explicitly provided Remove sensitive data Originals, assign items and files individually; index of information not automatically read")
    commands.add_parser("verify")
    args = ap.parse_args()
    try:
        defs = catalog()
        if args.command == "verify":
            result = verify_store(STORE,defs)
        else:
            data = bounded_read(args.response)
            result = validate(data,defs) if args.command=="check" else record(data,defs,STORE,args.attachment)
    except (OSError,ValueError,KeyError,TypeError,RecursionError,BadZipFile) as error:
        print(json.dumps(dict(valid=False,error=str(error)),ensure_ascii=False))
        return 2
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0


if __name__=="__main__":
    sys.stdout.reconfigure(encoding="utf8")
    raise SystemExit(main())
