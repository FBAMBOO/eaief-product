"""Project independently checked material returns onto the corresponding existing form entries."""
import json
from zipfile import ZipFile

from dispatch import sha
from f4_materials import verify_response


def project(root, catalog, items):
    base = root / "evidence/admission"
    cases = base / "project-development/returns"
    by_id = {item["id"]: item for item in items}
    tests = {}
    human = {}
    for path in sorted(cases.glob("*/independent-material-review.json")):
        review = json.loads(path.read_bytes())
        if review["schema"] != "eaief-current-materials-independent-review-v1":
            continue
        bundle = path.parent / "source.zip"
        if sha(bundle.read_bytes()) != review["zip_sha256"]:
            raise ValueError("Material, independent audit, inconsistent with receipt of ZIP")
        material_receipt=json.loads((path.parent/"materials-registration.json").read_bytes())["record"]
        previous = base / "returns" / review["human_response_sha256"]
        if sha((previous / "receipt.json").read_bytes()) != review["human_receipt_sha256"]:
            raise ValueError("Manual receipt records changed")
        with ZipFile(bundle) as archive:
            for member in review["member_files"]:
                raw = archive.read(member["name"])
                if sha(raw) != member["sha256"]:
                    raise ValueError("The material does not match the summary by the member")
                if not member["name"].endswith(".json"):
                    continue
                doc = json.loads(raw)
                if member["sha256"] == material_receipt["response_sha256"]:
                    folder = base / "f4-materials" / member["sha256"]
                    verify_response(folder,catalog)
                    if sha((folder/"receipt.json").read_bytes())!=material_receipt["receipt_sha256"]:
                        raise ValueError("Test the pre-receiving receipt summaries")
                    if (folder/"response.json").read_bytes()!=raw:
                        raise ValueError("The original test preparation did not match")
                    submitted = {r["node_id"]:r["material"] for r in doc["entries"]}
                    if set(submitted)!={r["node_id"] for r in review["f4"]}:
                        raise ValueError("Test preparation is incomplete")
                    for row in review["f4"]:
                        tests[row["node_id"]] = dict(material=submitted[row["node_id"]],needed=row["outstanding"])
                elif member["sha256"] == review["human_response_sha256"]:
                    if (previous/"response.json").read_bytes()!=raw:
                        raise ValueError("The original manual material did not match")
                    fields = {r["item_id"]:r["fields"] for r in doc["answers"] if not r["decision"]}
                    if set(fields)!={r["item_id"] for r in review["human"]}:
                        raise ValueError("On-site and receiving and inspection standards")
                    for row in review["human"]:
                        key = row["item_id"]
                        human[key] = dict(fields=fields[key],usable=row["usable"],needed=row["needed"])
        rdl_file=path.parent/"ac10-input/local-rdl-review.json"
        if rdl_file.is_file() and "S-SCOPE-W12-A10" in tests and "ENTRY-I-REPORT" in human:
            rdl=json.loads(rdl_file.read_bytes())
            git_input=path.parent/"ac10-input/manifest.json"
            workbook=json.loads((path.parent/"workbook-recheck.json").read_bytes())["AC10"]
            if rdl["git_input_manifest_sha256"]!=sha(git_input.read_bytes()) or rdl["workbook_sha256"]!=workbook["sha256"]:
                raise ValueError("RDL static verification inconsistent with Git input or standard answer")
            environments=",".join(f"{env} {count} Grandpa" for env,count in sorted(rdl["by_logical_source_environment"].items()))
            note=(f"This is it RDL Total {rdl['total_files']} Path,{rdl['unique_files']} Original copies of different originals, internal data sources cited as{environments}."
                  f"Checked against standard answers {workbook['columns']} Columns. Please return to your names SSRS Object version, data source coverage and actual parameters, verify export service.")
            tests["S-SCOPE-W12-A10"]["verified_local"]=note
            human["ENTRY-I-REPORT"]["usable"]+=" "+note
    for key,row in human.items():
        by_id[key]["context"].extend([dict(label="Materials received",text=row["usable"]),dict(label="Follow-up verification",text=row["needed"])])
    return dict(human=human, tests=tests)
