"""Bind the exact 020 distribution to the original and repeated install, plus native graph observations."""
import ast
import io
from pathlib import Path
import sys
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_019_certificate import symbols
from system_source_acceptance import ROOT,BASE,now,save,read,ref
from system_trace_release import paths
from system_release_impact import inventory

def run():
    parent,old=paths("019");out,pkg=paths("020")
    before,after=inventory(old),inventory(pkg);impact=read(out/"impact.json")
    assert impact["candidate"]==ref(pkg) and impact["parent"]==ref(old)
    assert set(impact["changed"])-{"inventory.json"}=={k for k in before.keys()|after.keys() if before.get(k)!=after.get(k)}
    with ZipFile(old) as src,ZipFile(pkg) as dst:
        fname="src/eaief/relations/__init__.py";historical="src/eaief/relations/reviewed_relations.py"
        a,b=symbols(src.read(fname)),symbols(dst.read(fname))
        alters=sorted(k for k in a.keys()|b.keys() if a.get(k)!=b.get(k))
        assert alters==["Relations._verified_root","Relations.evaluate"] and src.read(historical)==dst.read(historical)
        users={};nested={}
        for member in dst.namelist():
            if member.endswith(".py"):
                imports=[]
                for n in ast.walk(ast.parse(dst.read(member))):
                    if isinstance(n,ast.ImportFrom) and (n.module or "").startswith("eaief.relations"):
                        imports.extend(s.name for s in n.names)
                    if isinstance(n,ast.Import):imports.extend(s.name for s in n.names if s.name.startswith("eaief.relations"))
                if imports:users[member]=imports
            if member.endswith(".zip"):
                with ZipFile(io.BytesIO(dst.read(member))) as embedded:
                    nested[member]=[n for n in embedded.namelist() if n.endswith(".py") and b"eaief.relations" in embedded.read(n)]
    first=out/"installation/020/registered/complete.json";retry=out/"installation/020-r2/isolated/complete.json"
    for receipt in [first,retry]:
        m=read(receipt);status=read(receipt.parent/"after-close.json");ins=read(receipt.parent/"installation.json")
        assert m["clean_install_removed"] and m["release"]=="020" and ins["candidate_sha256"]==ref(pkg)["sha256"]
        assert status["exit"]==0 and status["stderr_bytes"]==0 and status["all_service_processes_exited"] and status["pg_data_and_private_root_removed"]
    failed=out/"installation/initial-failure.json";assert read(failed)["candidate"]==ref(pkg)
    core=out/"relations/run-001/execution.json";extra=out/"derivation-branches/run-001/execution.json"
    assert read(core)["candidate"]==read(extra)["candidate"]==ref(pkg)
    assert read(core)["passed"] and read(extra)["exit"]==0 and all(r["passed"] for r in read(extra.parent/"native.json")["observations"])
    save(out/"result.json",dict(issued_at=now(),revision="CR-F2-005",candidate=ref(pkg),parent=ref(old),build=ref(out/"candidate/build.json"),
        comparison=ref(out/"impact.json"),install=[ref(first),ref(retry)],installed=[ref(first),ref(retry)],initial_install_failure=ref(failed),
        native_source_evidence=ref(core),branch_authority=ref(extra),prior_defect=ref(BASE/"review/evidence-roots-018.json"),producer=ref(Path(__file__).resolve()),
        previous_members=len(before),current_members=len(after),equal_members=sum(before.get(k)==v for k,v in after.items()),
        source_diff=dict(affected=alters,unchanged_historical=historical,direct_imports=users,embedded_imports=nested),
        scope=dict(change="Transitive derivation, witness completeness and conflicts in Relations.evaluate; both current and reviewed launcher fingerprint modes tested.",
            checks="Three raw authority sources and three witnesses on one root, root/inner amendment and restoration, four graph units, 12 catalog, 47 relation, 7 aggregation, and two launcher modes. Both installation modes pass on 020; the initial isolated close temporarily observed lingering children and is preserved separately.",
            reuse="Compare original execution's caller/asset dependency closure. Model results remain bound to their original model, original product, and sealed outputs. Re-execute any current relations, analysis-workspace, U04/dynamic-lock path where the complete source closure differs.",
            gates="Candidate installation and specific synthetic observations. Formal DAG status comes from independent program, scoped claims and upstream states.")))
if __name__=="__main__":run()

