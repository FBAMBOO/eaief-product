"""Separate measured release behavior from previously observed unchanged component paths."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import BASE,ROOT,now,read,ref,save
from system_trace_release import PREVIOUS,paths


def inventory(package):
    with ZipFile(package) as z:
        pins=json.loads(z.read("inventory.json"))
        assert z.testzip() is None and set(z.namelist())==set(pins)|{"inventory.json"}
        assert all(sha256(z.read(k)).hexdigest()==v for k,v in pins.items())
        for key in pins:
            if key.endswith(".py"):compile(z.read(key),key,"exec")
        return pins


def run(version):
    base,pkg=paths(version)
    old=inventory(PREVIOUS);new=inventory(pkg)
    changed={k for k in set(old)|set(new) if old.get(k)!=new.get(k)}
    scopes={
        "runtime lifecycle and durable manager batch":(["ops/deploy/"],BASE/"release-016/r2/lifecycle/manifest.json"),
        "isolated native capacity/load and restore":(["ops/deploy/"],BASE/"release-016/r2/operations/run-001/closed.json"),
        "dbt/ReportViewer compiler, keyed outputs and release target":(["adapters/engineering/","adapters/analytics/","src/eaief/planning/","src/eaief/context/","src/eaief/catalog/","src/eaief/gates/","src/eaief/registry/"],BASE/"engineering/ac10/run-001/execution.json"),
        "metadata, source checkpoint and registry":(["adapters/source/","src/eaief/catalog/","src/eaief/registry/"],BASE/"source-acceptance/run-001/execution.json"),
        "Context Inspector UI, context and roles":(["integrations/20261130/context-inspector/","src/eaief/context/","src/eaief/gates/","src/eaief/ui/","integrations/20261126/W12-T08-context-v2/","ops/open_workspace"],BASE/"inspector/run-001/execution.json"),
        "numerical authorized register reader":(["src/eaief/context/","src/eaief/catalog/","src/eaief/gates/","src/eaief/registry/"],BASE/"release-016/r2/quantity/result.json"),
        "complete CASE-01 and downstream semantic read":(["src/eaief/","adapters/"],BASE/"cases/W12-T05/attempt-001/end.json"),
    }
    compatibility={}
    for name,(prefixes,report) in scopes.items():
        files={k for k in old|new if k.startswith(tuple(prefixes))}
        if not report.is_file():
            raise FileNotFoundError(report)
        compatibility[name]=dict(source=ref(report),module_pins={k:new.get(k) for k in sorted(files)},changed=sorted(files&changed),
            decision="REUSE_ONLY_NAMED_MATCHING_COMPONENT_EVIDENCE" if not files&changed else "RERUN_OR_ASSESS_IMPACT")
    installs=[]
    for variant in ("registered","isolated"):
        p=base/"installation"/version/variant/"complete.json"
        assert read(p)["clean_install_removed"] and read(p)["release"]==version
        installs.append(ref(p))
    results=list((base/"trace").glob("run-*/execution.json"))
    assert len(results)==1 and read(results[0])["candidate"]==ref(pkg)
    save(base/"result.json",dict(at=now(),candidate=ref(pkg),comparison_parent=ref(PREVIOUS),generator_manifest=ref(base/"candidate/build.json"),
        previous_member_count=len(old),current_member_count=len(new),changed_since_016_r2=sorted(changed),
        identical_to_016_r2=sum(old.get(k)==v for k,v in new.items()),trace=ref(results[0]),install=installs,component_reuse=compatibility,
        scope="Compared every original and distributed member. A prior receipt is attributable to its own version and its named unchanged component path. Combined workflows that depend on a changed member require new measurements. This comparison does not re-register prior runs as new executions."))


if __name__=="__main__":run(sys.argv[1])
