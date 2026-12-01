"""Reconcile the pre-existing optional report observer in the shared workspace's own manifest."""
import ast
from hashlib import sha256
from importlib.util import module_from_spec,spec_from_file_location
import json
from pathlib import Path
import posixpath
import subprocess
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_025 import LOCK,WS,CHOICES,ROOT,paths,ref,write
from system_choice_operations_025 import trial
from verify_system_reuse import checked,read
from verify_system_root_causes_025 import immutable

REL,ZIP=paths("036");AREA=REL.parent/"remediation-036/local-observer"
FILE="tests/engineering/reports.py";BACKUP=Path(LOCK).with_name("reviewed_reports.py").as_posix()
HOST="tests/context/native_model.py";OLD_COMMIT="416a68664e015413fc6f80936685b04bc9a5fd76"
SELF=Path(__file__).resolve()


def pin(data):return sha256(data).hexdigest()
def git(*args):return subprocess.check_output(["git",*args],cwd=ROOT)


def preflight():
    out=AREA/"preflight.json"
    if out.exists():return ref(out)
    impact=read(REL/"impact.json")
    lock=read(ROOT/LOCK);where=Path(LOCK).parent
    baseline="integrations/20261126/W12-T08-context-v2";origin=read(ROOT/baseline/"build.json")
    assert (ROOT/WS).read_bytes().count(ref(ROOT/LOCK)["sha256"].encode())==1
    sets={}
    for reviewed in (False,True):
        requested={LOCK:impact["workspace_pins"][LOCK],WS:impact["workspace_pins"][WS],baseline+"/build.json":lock["base_sha256"],
            baseline+"/launch.py":origin["launcher_sha256"],baseline+"/overlay.zip":origin["archive_sha256"]}
        for k,old in origin["base_components"].items():
            p=k;digest=old
            if k in lock["replacements"]:
                replacement=lock["replacements"][k];assert old==replacement["reviewed_sha256"]
                if reviewed:p=posixpath.normpath((where/replacement["reviewed_file"]).as_posix())
                else:digest=replacement["development_sha256"]
            requested[p]=digest
        if reviewed:
            router=(where/"reviewed_workflow.py").as_posix();requested[router]=lock["added"][router]
        else:requested.update(lock["added"])
        measured={k:pin((ROOT/k).read_bytes()) if (ROOT/k).is_file() else None for k in requested}
        mismatch=[k for k,h in measured.items() if requested[k]!=h]
        assert mismatch==[FILE],f"Unexpected mismatches in {'reviewed' if reviewed else 'development'} view: {mismatch}"
        sets["reviewed" if reviewed else "development"]=dict(expected=requested,measured=measured,mismatch=mismatch)
    active=(ROOT/FILE).read_bytes()
    with ZipFile(ZIP) as formal:reviewed_bytes=formal.read(FILE)
    assert git("status","--porcelain","--",FILE)==b""
    assert git("show","HEAD:"+FILE)==git("show",OLD_COMMIT+":"+FILE)==active
    assert git("show",OLD_COMMIT+"^:"+FILE)==reviewed_bytes
    commit034=git("log","-1","--format=%H","--",ref(paths("034")[0]/"impact.json")["path"]).decode().strip()
    git("merge-base","--is-ancestor",OLD_COMMIT,commit034)
    # Remove only the optional argument and the three guarded observer calls. All other syntax must match bytewise at AST level.
    edited=ast.parse(active);original=ast.parse(reviewed_bytes)
    run=next(fn for fn in edited.body if isinstance(fn,ast.FunctionDef) and fn.name=="run")
    assert [arg.arg for arg in run.args.kwonlyargs]==["observe_release"] and ast.literal_eval(run.args.kw_defaults[0]) is None
    run.args.kwonlyargs=[];run.args.kw_defaults=[];events=[]
    class OmitObserver(ast.NodeTransformer):
        def visit_If(self,node):
            if isinstance(node.test,ast.Name) and node.test.id=="observe_release":
                assert len(node.body)==1 and not node.orelse
                call=node.body[0].value;assert isinstance(call,ast.Call) and call.func.id=="observe_release"
                events.append([ast.unparse(a) for a in call.args]);return None
            return self.generic_visit(node)
    OmitObserver().visit(edited)
    assert ast.dump(edited)==ast.dump(original) and [v[-1] for v in events]==["'initial'","'update'","'rollback'"]
    return immutable(out,dict(program=ref(SELF),archive=ref(ZIP),views=sets,prior_lock=ref(ROOT/LOCK),prior_workspace=ref(ROOT/WS),
        observer_commit=OLD_COMMIT,observer_commit_time=git("show","-s","--format=%cI",OLD_COMMIT).decode().strip(),
        release_034_commit=commit034,release_034_commit_time=git("show","-s","--format=%cI",commit034).decode().strip(),
        committed_clean=True,observer_existed_before_034=True,default_behavior_ast_identical=True,observer_calls=events,
        historical_sha256=pin(reviewed_bytes),development_sha256=pin(active),backup=BACKUP))


def check(reviewed):
    spec=spec_from_file_location("checked_local_observer_workspace",ROOT/WS);ws=module_from_spec(spec);spec.loader.exec_module(ws)
    keys={FILE,BACKUP,HOST,LOCK,CHOICES};observed=set()
    def audit(event,args):
        if event=="open" and isinstance(args[0],str):
            p=Path(args[0]).resolve()
            if p.is_relative_to(ROOT):
                n=p.relative_to(ROOT).as_posix()
                if n in keys:observed.add(n)
    sys.addaudithook(audit);ws.check_base(reviewed=reviewed)
    actual=set(observed);assert actual.intersection({FILE,BACKUP})=={BACKUP if reviewed else FILE}
    assert {HOST,LOCK}<=actual and (CHOICES in actual)==(not reviewed)
    return immutable(AREA/f"workspace-{int(reviewed)}.json",dict(reviewed=reviewed,picked={name:ref(ROOT/name) for name in sorted(actual)},
        registration=ref(AREA/"repair.json"),passed=True))


def run():
    before=preflight();pre=read(checked(before));report=pre["development_sha256"]
    assert ref(ROOT/FILE)["sha256"]==report and pre["archive"]==ref(ZIP)
    impact=read(REL/"impact.json")
    with ZipFile(ZIP) as formal,ZipFile(paths("034")[1]) as original:
        archived=formal.read(FILE);old=json.loads(original.read(LOCK));old["added"][CHOICES]=impact["product_sha256"]
        previous=(json.dumps(old,ensure_ascii=False,indent=2)+"\n").encode()
        previous_ws=original.read(WS).replace(pin(original.read(LOCK)).encode(),pin(previous).encode())
    assert pin(previous)==pre["prior_lock"]["sha256"] and pin(previous_ws)==pre["prior_workspace"]["sha256"]
    old["replacements"][FILE]=dict(reviewed_file=Path(BACKUP).name,reviewed_sha256=pin(archived),development_sha256=report)
    updated=(json.dumps(old,ensure_ascii=False,indent=2)+"\n").encode()
    assert previous_ws.count(pin(previous).encode())==1
    write(BACKUP,b"",archived);write(LOCK,previous,updated);write(WS,previous_ws,previous_ws.replace(pin(previous).encode(),pin(updated).encode()))
    immutable(AREA/"repair.json",dict(preflight=before,candidate_before_and_after=pre["archive"],new_lock=ref(ROOT/LOCK),
        new_workspace=ref(ROOT/WS),active_observer=ref(ROOT/FILE),historical_observer=ref(ROOT/BACKUP),local_model_host=ref(ROOT/HOST)))
    for reviewed in (False,True):
        if not (AREA/f"workspace-{int(reviewed)}.json").exists():
            subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",SELF,"check",str(int(reviewed))],cwd=ROOT,check=True)
    assert ref(ZIP)==pre["archive"] and ref(ROOT/FILE)["sha256"]==report and ref(ROOT/BACKUP)["sha256"]==pre["historical_sha256"]
    external=REL.parent/"remediation-036/workspace-selection"
    assert all(read(external/f"installed-{mode}.json")["passed"] for mode in (0,1))
    return immutable(AREA/"independent-review.json",dict(program=ref(SELF),preflight=before,local_repair=ref(AREA/"repair.json"),
        candidate=ref(ZIP),installed=[ref(external/f"installed-{mode}.json") for mode in (0,1)],
        workspace=[ref(AREA/f"workspace-{mode}.json") for mode in (0,1)],passed=True))


if __name__=="__main__":
    if sys.argv[1:2]==["check"]:check(bool(int(sys.argv[2])))
    elif sys.argv[1:2]==["audit"]:print(preflight())
    else:print(run())
