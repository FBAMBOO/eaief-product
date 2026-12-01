"""Issue the sealed 019 installation and change-scope record from validated raw artifacts."""
import ast
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_trace_release import paths
from system_source_acceptance import ROOT,ref,read,save,now
from system_release_impact import inventory


def symbols(blob):
    result={}
    def walk(nodes,context=""):
        for n in nodes:
            if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)):result[context+n.name]=ast.dump(n,include_attributes=False)
            elif isinstance(n,ast.ClassDef):walk(n.body,context+n.name+".")
    walk(ast.parse(blob).body);return result


def run():
    prior,old=paths("018");out,current=paths("019")
    before,after=inventory(old),inventory(current);impact=read(out/"impact.json");changes=set(impact["changed"])
    assert impact["candidate"]==ref(current) and impact["parent"]==ref(old)
    assert changes-{"inventory.json"}=={k for k in before.keys()|after.keys() if before.get(k)!=after.get(k)}
    with ZipFile(old) as pre,ZipFile(current) as post:
        file="src/eaief/observability/__init__.py"
        aa,bb=symbols(pre.read(file)),symbols(post.read(file))
        altered=sorted(k for k in aa.keys()|bb.keys() if aa.get(k)!=bb.get(k));assert altered==["RunLedger.report"]
        history="src/eaief/observability/reviewed_ledger.py"
        assert post.read(history)==pre.read(file)
        direct={};embedded={}
        for fname in post.namelist():
            if fname.endswith(".py") and fname not in (file,history):
                tree=ast.parse(post.read(fname));imports=[]
                for n in ast.walk(tree):
                    if isinstance(n,ast.ImportFrom) and (n.module or "").startswith("eaief.observability"):imports.extend(k.name for k in n.names)
                    elif isinstance(n,ast.Import):imports.extend(a.name for a in n.names if a.name.startswith("eaief.observability"))
                if imports:direct[fname]=imports
            elif fname.endswith(".zip"):
                with ZipFile(io.BytesIO(post.read(fname))) as inside:
                    embedded[fname]=[n for n in inside.namelist() if n.endswith(".py") and b"observability" in inside.read(n)]
    assert set(direct)=={"src/eaief/ui/view_9/__init__.py","tests/ui/review_ops_fixture.py"}
    assert not any(embedded.values())
    inst=[out/"installation/019"/variant/"complete.json" for variant in ("registered","isolated")]
    for f in inst:
        m=read(f);assert m["clean_install_removed"] and m["release"]=="019"
    trace=out/"ac18/run-001/execution.json";u09=out/"score-workspace/run-001/execution.json";compat=out/"compatibility/execution.json"
    assert read(trace)["passed"]==read(trace)["total"]==34 and not read(trace)["failed"]
    assert all(v==0 for v in read(compat)["exit_codes"].values()) and all(v==0 for v in read(u09)["exit_codes"].values())
    for f in (trace,compat,u09):assert read(f)["candidate"]==ref(current)
    assert (out/"ac18/run-001/frozen-inputs.json").read_bytes()==(prior/"ac18/run-001/frozen-inputs.json").read_bytes()
    sources={
        "CASE-01":prior/"regression/run-001/CASE-01/end.json","CASE-02":prior/"regression/run-001/CASE-02/end.json",
        "source-time-boundaries":prior/"cards/run-001/execution.json","engineering":prior/"ac10/run-001/execution.json",
        "capacity":prior/"operations/repetitions.json","inspector":prior/"regression/run-001/U04/end.json",
        "quantity":prior/"quantity/result.json"}
    impact_rules=dict(M15_report="Every official average now checks both observed security counts and unknowns. Recompute any historical M15 report through this change or prove directly from its underlying raw cells that all six observed counters were zero on every scored population.",
        UI="The authenticated U09 live report is retested, including both fresh browser workflow and six explicitly zero-score-eligible false cases. The workspace launcher checks migrated current/previous component locks at startup.",
        other="The full member diff and per-operation closure remain mandatory. Unchanged module bytes support only the traceable caller/dependency chain of a historical run. Reported earlier measurements keep their original candidate hash and time; this installation certificate never promotes a prior result.")
    save(out/"result.json",dict(issued_at=now(),revision="CR-F2-005",candidate=ref(current),parent=ref(old),build=ref(out/"candidate/build.json"),
        comparison=ref(out/"impact.json"),compiler=ref(Path(__file__).resolve()),previous_members=len(before),current_members=len(after),
        equal_members=sum(a==before.get(k) for k,a in after.items()),installed=[ref(f) for f in inst],install=[ref(f) for f in inst],
        preregistered_018_scoring_failure=ref(prior/"ac18/run-001/execution.json"),scoring=ref(trace),workspace=ref(u09),prior_api_regression=ref(compat),
        source_diff=dict(added_historical_member=history,changed_callable=altered,unchanged_callable_count=len(aa)-len(altered),
            direct_imports=direct,nested_archive_import_matches=embedded),
        dependencies=dict(raw_prior_candidates={k:ref(f) for k,f in sources.items()},adoption_rules=impact_rules),
        scope="Isolated synthetic reference package under 005. This certificate binds the exact distribution, installation and enumerated measured local workflows. An independent program and the active DAG determine which original card or gate can adopt a given result."))
if __name__=="__main__":run()

