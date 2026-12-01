"""Prepare the no-averaging scoring correction and test both workspace families on the sealed package."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_trace_release import paths,SERVICE
from system_source_acceptance import ROOT,BASE,ref,read,save,now
from system_release_impact import inventory
from system_release_018 import write

OLDER,SOURCE=paths("018")
OUT,PACKAGE=paths("019")
OBS="src/eaief/observability/__init__.py"
REVIEWED="src/eaief/observability/reviewed_ledger.py"
WS="integrations/20261130/context-inspector/workspace.py"
LOCK="integrations/20261130/context-inspector/development-components.json"
DIAG=ROOT/"tests/observability/product_ledger.py"


def build():
    assert ref(SOURCE)["sha256"]=="45c9d40a39c8b6f82a8bfd41e3c79bb7a24d7cdd1a905fd2fcd9ee834dc04b4d"
    assert ref(ROOT/OBS)["sha256"]=="6dd84b10e460e18f07f4c3e917eef0a9e2d0a27fbb0c80fd8e5d34bbd844f345"
    with ZipFile(SOURCE) as z:
        prev,old_lock,old_ws=(z.read(k) for k in (OBS,LOCK,WS))
    checksum=lambda raw:sha256(raw).hexdigest()
    assert checksum(prev)=="51252107af38dbd53a07f5c156f012cfa73b4865466d636cdcc3e9e63f85057d"
    manifest=json.loads(old_lock)
    record=dict(module="eaief.observability",reviewed_file="../../../"+REVIEWED,reviewed_sha256=checksum(prev),development_sha256=ref(ROOT/OBS)["sha256"])
    manifest["replacements"][OBS]=record
    assert read(ROOT/"integrations/20261126/W12-T08-context-v2/build.json")["base_components"][OBS]==checksum(prev)
    new_lock=(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n").encode()
    before,after=checksum(old_lock).encode(),checksum(new_lock).encode()
    assert old_ws.count(before)==1
    write(REVIEWED,b"",prev)
    write(LOCK,old_lock,new_lock)
    write(WS,old_ws,old_ws.replace(before,after))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    from build import build as bundle
    bundle(PACKAGE.parent,SOURCE,[OBS,REVIEWED,LOCK,WS])
    old,new=inventory(SOURCE),inventory(PACKAGE)
    for path,records in ((SOURCE,old),(PACKAGE,new)):
        with ZipFile(path) as z:records["inventory.json"]=checksum(z.read("inventory.json"))
    rows=[]
    for k in sorted(old.keys()|new.keys()):
        rows.append(dict(path=k,before=old.get(k),after=new.get(k),status="added" if k not in old else "equal" if old[k]==new[k] else "changed"))
    save(OUT/"impact.json",dict(candidate=ref(PACKAGE),parent=ref(SOURCE),registered_at=now(),members=rows,
        scoring_defect=ref(OLDER/"ac18/run-001/execution.json"),changed=[r["path"] for r in rows if r["status"]!="equal"],
        scope="Metadata manifest, locker and byte-exact historical copy accompany the single scoring rule. Reassess reports through M15, including all matrix admission and workspace clients; do not redate prior component runs."))


def check_modes():
    from system_release_018_compat import SELF as companion
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    out=OUT/"compatibility";out.mkdir()
    before=BASE/"release-018/impact.json"
    pins=[ROOT/"evidence/X-SCOPE-W12-T03/attempt-001"/f for f in ("registered-inputs.json","receipts.jsonl","event-source.json")]
    pins+=[ROOT/"evidence/W02-T03/attempt-002/audit.json",ROOT/"evidence/W03-T03/attempt-001/product-comparison/history.json",DIAG]
    save(out/"protocol.json",dict(candidate=ref(PACKAGE),registered_at=now(),driver=ref(Path(__file__).resolve()),prior=ref(before),
        compatibility=[ref(p) for p in pins],expected="Current and reviewed cold starts bind all source digests; all existing observation-ledger checks pass on installed code."))
    opening=now();codes={}
    with TemporaryDirectory(prefix="rel019-",ignore_cleanup_errors=True) as temp:
        home=Path(temp).resolve();candidate_env.CANDIDATE=PACKAGE;candidate_env.stage(home,"trial")
        for p in pins:
            dest=home/p.relative_to(ROOT);dest.parent.mkdir(parents=True,exist_ok=True)
            if not dest.is_file():dest.write_bytes(p.read_bytes())
            assert dest.read_bytes()==p.read_bytes()
        for label,command in (("current",[Path(__file__).resolve(),"mode",home,"current",out]),("reviewed",[Path(__file__).resolve(),"mode",home,"reviewed",out]),
                              ("ledger",[home/DIAG.relative_to(ROOT),home/".runtime/verified",out/"native"])):
            run=subprocess.run([SERVICE,"-I","-B","-X","utf8",*command],cwd=ROOT,capture_output=True,timeout=360)
            (out/(label+".log")).write_bytes(run.stdout+run.stderr);codes[label]=run.returncode
    save(out/"execution.json",dict(registration=ref(out/"protocol.json"),candidate=ref(PACKAGE),started_at=opening,ended_at=now(),exit_codes=codes,
        raw=[ref(p) for p in sorted(out.rglob("*")) if p.is_file()]))
    assert not any(codes.values()),codes


if __name__=="__main__":
    if sys.argv[1]=="build":build()
    elif sys.argv[1]=="check":check_modes()
    elif sys.argv[1]=="mode":
        import system_release_018_compat as helper
        helper.PKG=PACKAGE
        helper.modules(Path(sys.argv[2]),sys.argv[3],Path(sys.argv[4]))
    else:raise ValueError(sys.argv[1])

