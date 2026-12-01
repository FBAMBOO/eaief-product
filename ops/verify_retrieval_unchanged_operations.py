"""Check the existing 024 native-operation closures through every retrieval research build."""
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_equivalence_024 import PREFIX, STUDIES
from verify_system_install_receipts_029 import inventory
from verify_system_reuse import OUT, ROOT, canonical, checked, read, ref
from verify_system_root_causes_025 import immutable


def verify():
    certificate = ref(OUT/"equivalence-024.json")
    original = read(checked(certificate))
    graph = {n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    builds, manifests = [], []
    for number in range(24,33):
        folder = OUT.parent/f"release-{number:03d}"
        subject = ref(folder/"candidate/EAIEF-REF.zip")
        with ZipFile(checked(subject)) as archive:
            current = inventory(archive)
        if builds:
            impact = read(folder/"impact.json")
            build = read(checked(impact["build"]))
            assert impact["parent"] == builds[-1] and impact["candidate"] == subject
            assert build["candidate_sha256"] == subject["sha256"] and build["previous"] == builds[-1]["sha256"]
        else:
            assert subject == original["candidate"]
        builds.append(subject)
        manifests.append(current)
    for link in original["original_plans"]:
        checked(link)
    for file,pin in original["external_pins"].items():
        checked(dict(path=file,sha256=pin))
    rows = {}
    for node,rule in original["nodes"].items():
        assessment = read(checked(rule["review"]))
        assert rule["status"] == assessment["nodes"][node]["status"] == "PASS"
        assert rule["criterion_sha256"] == canonical(graph[node])
        source = Path(rule["review"]["path"]).stem
        prefixes = PREFIX[STUDIES[source][0]]
        previous = {p:h for p,h in manifests[0].items() if p.startswith(prefixes)}
        assert previous and rule["components"]
        for package in manifests:
            assert all(package.get(p) == h for p,h in rule["components"].items())
            assert {p:h for p,h in package.items() if p.startswith(prefixes)} == previous
        rows[node] = dict(review=rule["review"],criterion=rule["criterion_sha256"],
            scope=rule["finding"],recorded_members=len(rule["components"]),source_candidate=rule["source_candidate"])
    assert {"SYS-T-AC02-P","SYS-T-AC02-R","SYS-T-AC11-R"} <= rows.keys()
    return immutable(OUT.parent/"remediation-032/review/unchanged-operations.json",dict(
        program=ref(Path(__file__).resolve()),original=certificate,versions=builds,nodes=rows,
        linked_open_cards={"W12-A02":["SYS-T-AC02-P","SYS-T-AC02-R"],"W12-A11":["SYS-T-AC11-R"]},
        scope="Byte identities of previously assessed, explicitly named native operation closures. Original assessment and window retained."))


if __name__=="__main__":
    print(verify())
