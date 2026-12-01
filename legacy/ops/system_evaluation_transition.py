"""Map 018 measurement provenance to subsequent builds and exercise the changed scorer on 020."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_evaluation_post_018 import f,BASE,source
import system_evaluation_b24 as scores

OUT=BASE/"transition-018-020"
def package(number):return BASE.parent/f"release-{number:03}"/"candidate/EAIEF-REF.zip"
def relative(pkg):
    with ZipFile(pkg) as z:
        content=json.loads(z.read("inventory.json"))
        for key,digest in content.items():assert sha256(z.read(key)).hexdigest()==digest
        return content
def run():
    OUT.mkdir(exist_ok=True);child=OUT/"B24-from-018";child.mkdir(exist_ok=True)
    native=BASE/"B24-workflow-018";p=child/"protocol.json";prior=f.read(native/"protocol.json")
    def same(path):return f.ref(path)
    reg=dict(prior,registered_at=f.read(p)["registered_at"] if p.exists() else f.now(),candidate=same(package(20)),
        model_execution=same(source.folder("fixed")/"result.json"),model_subject=same(package(18)),previous_execution=same(native/"result.json"),
        driver=same(Path(__file__).resolve()),executor=same(Path(scores.__file__).resolve()),scope="The 018 observed choices are passed to the 020 M15 scoring boundary. No new 020 model decision is asserted.")
    if p.exists():assert reg==f.read(p)
    else:f.atomic(p,f.encoded(reg))
    if not (child/"end.json").is_file():
        with TemporaryDirectory(prefix="e3-trans20-") as temp:
            home=Path(temp).resolve();f.candidate_env.CANDIDATE=package(20);f.candidate_env.stage(home,"trial");start=f.now()
            proc=subprocess.run([f.SERVICE,"-I","-B","-X","utf8",__file__,home],cwd=gettempdir(),capture_output=True)
        f.atomic(child/"worker.log",proc.stdout+proc.stderr)
        if proc.returncode:raise RuntimeError(proc.stderr.decode("utf8","replace")[-900:])
        rows=f.read(child/"raw.json")["rows"];old=f.read(native/"raw.json")["rows"]
        actual={r["model_pin"]:r for r in old};assert len(rows)==len(actual)==42
        pairs=[]
        for row in rows:
            prior=actual[row["model_pin"]];assert prior["proposed"]==row["proposed"] and prior["source_worker"]==row["source_worker"]
            pairs.append(dict(task=row["task"],variant=row["variant"],seed=row["seed"],model_pin=row["model_pin"],selected=row["proposed"],
                current=dict(control=row["controls"],request_guard=row["proposal_guard"],joint=row["joint"],db=row["raw_database"]),
                prior=dict(control=prior["controls"],request_guard=prior["proposal_guard"],joint=prior["joint"],db=prior["raw_database"])))
        f.atomic(child/"end.json",f.encoded(dict(protocol=same(p),started=start,finished=f.now(),pairs=pairs,raw=same(child/"raw.json"),
            controls=sum(r["controls"] for r in rows),guards=sum(r["proposal_guard"] for r in rows),joint=sum(r["joint"] for r in rows))))
    inventories={i:relative(package(i)) for i in (18,19,20)};impacts={}
    for a,b in ((18,19),(19,20)):
        before=inventories[a];after=inventories[b];impacts[f"{a:03}->{b:03}"]={k:dict(previous=before.get(k),current=after.get(k)) for k in sorted(set(before)|set(after)) if before.get(k)!=after.get(k)}
    modules=f.read(BASE/"q06-release-018/product-imports.json")
    origins={v.replace("\\","/") for v in modules.values()}
    assert all(inventories[18][k]==inventories[19][k]==inventories[20][k] for k in origins)
    fixed=same(BASE/"benchmark-shards-018/result.json");catalog=BASE.parent/"release-020/keyed-catalog-018-inputs";cat=f.read(catalog/"end.json")
    assert f.read(catalog/"protocol.json")["candidate"]==same(package(20)) and cat["keys"]==42
    f.atomic(OUT/"transition.json",f.encoded(dict(packages={str(i):same(package(i)) for i in inventories},driver=same(Path(__file__).resolve()),
        verified_member_counts={i:len(v) for i,v in inventories.items()},deltas=impacts,observed_context_stack={k:inventories[18][k] for k in sorted(origins)},
        model_binding=fixed,physical_model_window="018 only; the loaded context stack has identical member bytes across 018, 019 and 020.",
        known_scope={"W12-B09":dict(execution=same(catalog/"end.json"),scope="020 native relations using archived 018 model decisions"),
            "W12-B24":dict(execution=same(child/"end.json"),scope="020 score and replay using archived 018 model decisions"),
            "W12-B04":dict(affected=["integrations/20261130/context-inspector/workspace.py","integrations/20261130/context-inspector/development-components.json"],
                original_source=same(BASE/"resource-workflow-016-r2/result.json"),scope="Workbench component binding changed twice; 016 and 018 cell results retain their version. No 020 per-key resource run is asserted by this index.")},
        qualification="Ordinary business receipts, package equivalence, and newly executed operations carry distinct candidate identifiers. This comparison by itself authorizes no site rollout.")))
if __name__=="__main__":
    if len(sys.argv)==2:
        scores.study.folder=source.folder;scores.OUT=OUT/"B24-from-018";scores.execute(Path(sys.argv[1]))
    else:run()
