"""Bind independently reviewed isolated builds to their original integration decisions and base receipts."""
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from check_confirmation import decode
from incremental_decisions import fingerprint
from project_dispatch import ROOT, CASE, DEST, check, sha, formatted
from project_scope_registration import case_writer
from repair_intake import checked_file, stamp
from f4_repairs import approved_item

BUILDS = CASE/"f4-remediation/builds"
PROTOCOLS = CASE/"f4-remediation/protocols"


# Historical receipts refer to exact bytes from earlier accepted builds. Live starts always check the checkout.
ARCHIVED_COMPONENTS = {
    ("src/eaief/gates/profiles/__init__.py","6c0e7311a86e05a63b4d0f51fada2416235d3913a3bb4a8580ccb0a309cd09de"): "reviewed_profile_gate.py",
    ("src/eaief/knowledge/invalidation/__init__.py","1abc100378c071669f015cf26949123399c70ef543b913445f1ba4e005782150"): "reviewed_knowledge_invalidation.py",
}


def check_component(path, pin, receipt_history):
    copy = ARCHIVED_COMPONENTS.get((path,pin)) if receipt_history else None
    if copy:
        folder = ROOT / "integrations/20261130/context-inspector"
        checked_file(dict(path=(folder/copy).relative_to(ROOT).as_posix(),sha256=pin),folder)
    else:
        checked_file(dict(path=path,sha256=pin),ROOT)


def verify(build, item, *, receipt_history=False):
    folder=ROOT/"integrations"
    manifest=decode(checked_file(build["manifest"],folder))
    bundle=build["bundle"]
    checked_file(bundle,folder)
    review=decode(checked_file(build["review"],ROOT/"evidence"))
    check(review["subject_sha256"]==build["manifest"]["sha256"] and
          review["status"] in ("ACCEPTED","BOUNDED_TECHNICAL_ACCEPT","ACCEPT_INTERNAL_BUILD") and
          review["producer_id"]==manifest["producer_id"] and
          review["reviewer_id"].strip().casefold()!=manifest["producer_id"].strip().casefold()
          and review["reviewer_id"].strip(), "Build without the same version of independent evaluation")
    receipt=item.get("registered_decision",{})
    check(receipt.get("decision")=="APPROVE" and build["authority_sha256"]==receipt["receipt_sha256"] and
          manifest["node_id"]==item["node_id"]==build["node_id"] and
          item["target_sha256"]==build["approved_target_sha256"], "isolated build is different from approved amendments")
    check(review["node_id"]==build["node_id"] and manifest["producer_id"].strip(), "Build rating not compatible")
    if build["node_id"]=="W12-T08":
        check(manifest["schema"]=="eaief-isolated-workspace-build-v1" and
              manifest["owner_decision_sha256"]==receipt["response_sha256"], "The construction of the desktop does not match the source")
        launcher=(ROOT/build["manifest"]["path"]).parent/"launch.py"
        check(sha(launcher.read_bytes())==manifest["launcher_sha256"], "Workstation starter changed")
        for path,pin in manifest["base_components"].items():
            check_component(path,pin,receipt_history)
        expected=manifest["archive_sha256"]
        members=manifest["archive_members"]
        approved=manifest["approved_target_sha256"]
    else:
        check(build["node_id"]=="W12-T09" and manifest["schema"]=="eaief-isolated-integration-v1" and
              manifest["registered_decision_sha256"]==receipt["receipt_sha256"], "Execute Build Source Unmatched")
        for path,pin in (manifest["support_files"] | manifest["original_product_sources"]).items():
            check_component(path,pin,receipt_history)
        source_root=Path(build["manifest"]["path"]).parent.parent
        for path,pin in manifest["integration_sources"].items():
            checked_file(dict(path=(source_root/path).as_posix(),sha256=pin),ROOT/"integrations")
        for src in manifest["original_scope_material"]:
            checked_file(src,ROOT)
        expected=manifest["artifact"]["sha256"]
        members=manifest["artifact"]["members"]
        approved=manifest["scope_approval_target_sha256"]
    check(expected==bundle["sha256"] and approved==item["target_sha256"],"The construction did not match the trial version")
    with ZipFile(ROOT/bundle["path"]) as archive:
        check(sorted(archive.namelist())==sorted(members), "Isolation Builder does not match")
        check(all(sha(archive.read(n))==pin for n,pin in members.items()),"Separated build member content changed")
    check(stamp(receipt["received_at"])<=stamp(review["reviewed_at"])<=stamp(build["registered_at"])<=datetime.now(timezone.utc),
          "The time order of build eligibility does not match")


def register(node, manifest_file, bundle_file, review_file):
    with case_writer(DEST):
        manifest=decode(Path(manifest_file).read_bytes())
        item=approved_item(node,target=manifest.get("approved_target_sha256") or manifest.get("scope_approval_target_sha256"))
        def ref(file):
            p=Path(file).resolve()
            return dict(path=p.relative_to(ROOT).as_posix(),sha256=sha(p.read_bytes()))
        build=dict(node_id=node, approved_target_sha256=item["target_sha256"],
                   authority_sha256=item["registered_decision"]["receipt_sha256"],
                   manifest=ref(manifest_file), bundle=ref(bundle_file), review=ref(review_file))
        for path in BUILDS.glob("*.json"):
            previous=decode(path.read_bytes())
            if all(previous[k]==v for k,v in build.items()):
                check(path.stem==sha(path.read_bytes()),"Build a registry summary that does not match")
                verify(previous,item)
                return path
        build["registered_at"]=datetime.now(timezone.utc).isoformat()
        verify(build,item)
        raw=formatted(build)
        dest=BUILDS/(sha(raw)+".json")
        BUILDS.mkdir(parents=True,exist_ok=True)
        with dest.open("xb") as handle:
            handle.write(raw)
        return dest


def verify_protocol(record, build):
    protocol=decode(checked_file(record["protocol"],ROOT/"integrations"))
    review=decode(checked_file(record["review"],ROOT/"evidence"))
    product_node=record.get("product_node",record["node_id"])
    if product_node!=record["node_id"]:
        from project_dispatch import frozen
        nodes=frozen()[1]
        check(product_node in nodes[record["node_id"]]["deps"], "The test product must be a direct precursor to this test")
    check(protocol["schema"]=="eaief-isolated-retest-protocol-v1" and product_node==build["node_id"] and
          protocol["node_id"]==record["node_id"]==review["node_id"] and
          protocol["manifest_sha256"]==build["manifest"]["sha256"] and
          record["build_receipt"]==build["receipt_sha256"],"Reconcile protocol version not consistent")
    checked_file(dict(path=protocol["driver_path"],sha256=protocol["driver_sha256"]),ROOT/"integrations")
    for path,pin in (protocol.get("support",{}) | protocol["frozen_inputs"]).items():
        checked_file(dict(path=path,sha256=pin),ROOT)
    driver=protocol["case_driver"]
    if protocol.get("case_driver_location",driver.get("location"))=="product_archive":
        with ZipFile(ROOT/build["bundle"]["path"]) as bundle:
            check(sha(bundle.read(driver["path"]))==driver["sha256"],"Archived scene implementer changed")
    else:
        checked_file(driver,ROOT)
    check(review["subject_sha256"]==record["protocol"]["sha256"] and review["status"] in
          ("ACCEPTED","BOUNDED_TECHNICAL_ACCEPT","ACCEPT_INTERNAL_BUILD") and review["producer_id"].strip() and
          review["reviewer_id"].strip() and review["producer_id"].strip().casefold()!=review["reviewer_id"].strip().casefold() and
          stamp(review["reviewed_at"])<=stamp(record["registered_at"])<=datetime.now(timezone.utc),
          "Lack of independent review of test protocols")
    return protocol


def register_protocol(node, protocol_file, review_file, product_node=None):
    with case_writer(DEST):
        build=available(ROOT,datetime.now(timezone.utc))[product_node or node]
        def reference(file):
            p=Path(file).resolve()
            return dict(path=p.relative_to(ROOT).as_posix(),sha256=sha(p.read_bytes()))
        record=dict(node_id=node,build_receipt=build["receipt_sha256"],protocol=reference(protocol_file),review=reference(review_file))
        if product_node and product_node!=node:
            record["product_node"]=product_node
        for file in PROTOCOLS.glob("*.json"):
            saved=decode(file.read_bytes())
            if all(saved.get(k)==v for k,v in record.items()):
                check(file.stem==sha(file.read_bytes()),"protocol registered document discrepancy")
                verify_protocol(saved,build)
                return file
        record["registered_at"]=datetime.now(timezone.utc).isoformat()
        verify_protocol(record,build)
        raw=formatted(record)
        path=PROTOCOLS/(sha(raw)+".json")
        PROTOCOLS.mkdir(parents=True,exist_ok=True)
        with path.open("xb") as stream:
            stream.write(raw)
        return path


def available(root, at, *, receipt_history=False):
    folder=root/BUILDS.relative_to(ROOT)
    releases={}
    for file in sorted(folder.glob("*.json")):
        raw=file.read_bytes()
        build=decode(raw)
        check(file.stem==sha(raw),"Build Record Filename does not match digest")
        if stamp(build["registered_at"])>at:
            continue
        item=approved_item(build["node_id"],receipt=build["authority_sha256"],target=build["approved_target_sha256"])
        verify(build,item,receipt_history=receipt_history)
        row=dict(build,receipt_sha256=file.stem,base_subjects={k:v for k,v in item["prior_affected_subjects"].items() if k!=item["node_id"]})
        previous=releases.get(build["node_id"])
        if previous is None or stamp(row["registered_at"])>stamp(previous["registered_at"]):
            releases[build["node_id"]]=row
        elif row["registered_at"]==previous["registered_at"]:
            check(row==previous,"At the same time, it was recorded that two different structures were built.")
    products=dict(releases)
    for file in sorted((root/PROTOCOLS.relative_to(ROOT)).glob("*.json")):
        raw=file.read_bytes()
        check(sha(raw)==file.stem,"protocol registered document discrepancy")
        record=decode(raw)
        test=record["node_id"]
        build=products.get(record.get("product_node",test))
        if stamp(record["registered_at"])>at or not build or build["receipt_sha256"]!=record["build_receipt"]:
            continue
        verify_protocol(record,build)
        previous=releases.get(test,{}).get("retest_protocol")
        if not previous or stamp(record["registered_at"])>stamp(previous["registered_at"]):
            releases[test]=dict(build,retest_protocol=dict(record,receipt_sha256=file.stem))
        elif record["registered_at"]==previous["registered_at"]:
            check(file.stem==previous["receipt_sha256"],"Conflict between agreements at the same time")
    return releases


def bind(offer, release, states, registry):
    for node,pin in release["base_subjects"].items():
        if states[node]["status"]!="ACCEPTED" or registry["records"][node]["subject_sha256"]!=pin:
            offer["conditions"].append("The affected base version needs to be re-verified"+node)
    if not release.get("retest_protocol"):
        offer["conditions"].append("Waiting for independent verification of this version of the double-check protocol")
    target=offer["target"]
    target["product_subjects"].update(release["base_subjects"])
    protocol=release.get("retest_protocol",{})
    if protocol.get("product_node"):
        parent=protocol["product_node"]
        if states[parent]["status"]=="ACCEPTED":
            target["product_subjects"][parent]=registry["records"][parent]["subject_sha256"]
        else:
            offer["conditions"].append("Site of product sources awaiting review"+parent)
    target["integration_build"]=release
    target["manifest"]["adapter"]+="/ integrated construction"+release["manifest"]["sha256"]
    offer["target_sha256"]=fingerprint(target)
    offer["eligible"]=offer["eligible"] and not offer["conditions"]


if __name__=="__main__":
    if sys.argv[1:2]==["--protocol"]:
        print(register_protocol(*sys.argv[2:]))
    else:
        print(register(*sys.argv[1:]))
