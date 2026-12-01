"""Case-specific positive equivalence for unchanged source and knowledge flows, including sealed external loaders."""
import ast
from pathlib import Path
import sys
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_system_finding_knowledge as finding
import verify_system_knowledge_cases as knowledge
import verify_system_source_cases as source
from verify_system_install_018 import verify as installed
from verify_system_installed import inventory,ROOT,OUT,read,checked,ref,save,digest

def verify():
    receipt=installed();cert=read(checked(receipt))
    current,_=inventory(cert["candidate"]);prior,_=inventory(cert["parent"])
    assert set(prior)<=set(current)
    same={k:sha for k,sha in prior.items() if current[k]==sha}
    source_members=("adapters/source/","src/eaief/catalog/","src/eaief/registry/","src/eaief/storage/","tests/catalog/","tests/sources/","tests/registry/","tests/storage/")
    knowledge_members=("src/eaief/knowledge/","tests/knowledge/","src/eaief/validation/","tests/validation/")
    evidence=OUT.parent;old_reports=[source.verify(),knowledge.verify(),finding.verify()]
    def closure(prefixes):
        selected={k:h for k,h in prior.items() if k.startswith(prefixes)}
        assert selected and set(selected)<=set(same) and {k for k in current if k.startswith(prefixes)}==set(selected)
        return selected
    source_code=closure(source_members);knowledge_code=closure(knowledge_members)
    external={}
    with ZipFile(checked(cert["candidate"])) as package:
        code=package.read("src/eaief/knowledge/__init__.py")
        pin_table=next(ast.literal_eval(x.value) for x in ast.walk(ast.parse(code)) if isinstance(x,ast.Assign) and isinstance(x.targets[0],ast.Name) and x.targets[0].id=="hashes")
        for name,sha in pin_table.items():
            resource=ref(ROOT/".runtime/verified/F11"/name);assert resource["sha256"]==sha;external[resource["path"]]=sha
    plans=[evidence/"source-acceptance/run-001/protocol.json",evidence/"acceptance/source/run-001/registration.json",evidence/"acceptance/knowledge/run-001/registration.json",evidence/"evaluation/W12-A15-N-016-r2/protocol.json",evidence/"acceptance/purpose-restore/run-001/registration.json",evidence/"acceptance/knowledge-withdrawal/run-001/registration.json"]
    external_plans=[]
    for f in plans:
        p=read(f);assert p["candidate"]==cert["parent"];external_plans.append(ref(f))
        for k in ("assets","driver","fixture","original_http","runner"):
            if k not in p:continue
            a=p[k];links=list(a.values()) if isinstance(a,dict) and "path" not in a else (a if isinstance(a,list) else [a])
            for obj in links:
                if isinstance(obj,dict) and "path" in obj:checked(obj);external[obj["path"]]=obj["sha256"]
    nodes={}
    for r in old_reports:
        a=read(checked(r));assert a["run_binding"]["candidate"]==cert["parent"]
        for node,b in a["nodes"].items():
            if b["status"]!="PASS":continue
            is_source=node.startswith(("SYS-T-AC02-","SYS-T-AC11-"))
            components=source_code if is_source else knowledge_code
            reason=("Source metadata HTTP, native scope and catalog/registry adapter routines and their storage fixtures are unchanged. The original source receipt, permitted versions, check-point and scoped observations remain bound to the same hard predicate." if is_source else "All KnowledgeService, invalidation and native authority fixture members are byte-identical. The external state machine and guard files are hard-pinned at product load and rechecked. The same signed content, purpose, source, approvals, restore and withdrawal cases reached these direct native entry points without the changed case UI, relation evaluator, analytical trace or gate profile.")
            assert b["criterion_sha256"] and b["requirements"]
            nodes[node]=dict(review=r,components=components,finding=reason,criterion_sha256=b["criterion_sha256"])
    assert len(nodes)==14
    return save("equivalence-018",dict(revision="CR-F2-005",baseline=cert["baseline"],candidate=cert["candidate"],parent=cert["parent"],recalculator=ref(Path(__file__).resolve()),nodes=nodes,original_plans=external_plans,external_pins=external,installation=receipt,scope="Only the named full-predicate source and knowledge observations. All remaining nodes require separate evaluation."))
if __name__=="__main__":print(verify())
