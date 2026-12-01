"""Verify the host component by a clean install and reconciliation of archived on-wire observations."""
import ast
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_native_context_slot_033 as slot
from verify_system_reuse import checked,ref,read
from verify_system_root_causes_025 import immutable

AREA=slot.BASE/"native-context-slot/installable"
MEMBER="tests/context/native_model.py"


def file_hash(p):return sha256(p.read_bytes()).hexdigest()


def methods(src):
    [node]=[x for x in ast.parse(src).body if isinstance(x,ast.ClassDef) and x.name=="LocalModel"]
    return {x.name:ast.dump(x,include_attributes=False) for x in node.body if isinstance(x,ast.FunctionDef)}


def verify():
    end=read(AREA/"end.json");reg=read(checked(end["registration"]));raw=read(checked(end["raw"]))
    component=checked(reg["component"]);archive=checked(reg["archive"]);before=read(checked(reg["prior"]))
    assert reg["archive"]==before["archive"]==raw["archive"] and raw["component"]==ref(component)
    with ZipFile(component) as addon,ZipFile(archive) as base:
        assert set(addon.namelist())=={"native_model.py","profile.json","__main__.py","README.md"} and addon.testzip() is None
        manifest=json.loads(addon.read("profile.json"));files=json.loads(base.read("inventory.json"))
        update=addon.read("native_model.py")
        assert manifest["base"]==ref(archive) and manifest["member"]==MEMBER and files[MEMBER]==manifest["original_sha256"]
        assert sha256(update).hexdigest()==manifest["installed_sha256"]==raw["installed_sha256"]
        orig_methods=methods(base.read(MEMBER));now_methods=methods(update)
        assert orig_methods["tokenize"]==now_methods["tokenize"] and orig_methods["__init__"]==now_methods["__init__"]
        with TemporaryDirectory(prefix="review-eaief-033-host-") as temp:
            home=Path(temp).resolve()
            assert all((home/name).resolve().is_relative_to(home) for name in base.namelist())
            base.extractall(home)
            old={name:file_hash(home/name) for name in files};assert old==files
            cmd=[sys.executable,"-I","-B",str(component),"--archive",str(archive),"--install-root",str(home)]
            own=[json.loads(subprocess.run(cmd,check=True,capture_output=True).stdout) for _ in range(2)]
            assert [r["status"] for r in own]==["installed","already-installed"]
            assert own==read(checked(end["installation"]))["installation"]
            changed=[name for name in files if file_hash(home/name)!=old[name]]
            assert changed==[MEMBER] and (home/MEMBER).read_bytes()==update
    orig=slot.archived(read(slot.AREA/"registration.json")["sources"])
    assert raw["weights"]==read(slot.AREA/"registration.json")["weights"]
    runs={}
    for run in raw["rows"]:
        selection=run["selection"];opted=selection!="default"
        props=[r for r in run["transport"] if r["line"]=="GET /props HTTP/1.1"]
        posts=[r for r in run["transport"] if r["line"]=="POST /completion HTTP/1.1"]
        assert len(props)==int(opted) and len(posts)==2 and len({x["port"] for x in posts})==2
        if opted:assert props[0]["port"]==posts[1]["port"]
        observed={}
        for cell in run["cells"]:
            k=cell["id"];prior=orig["budget",k,42];n=cell["normal"];withdrawn=cell["withdrawn"]
            assert withdrawn["error_type"]=="PermissionError" and not withdrawn["transport"] and not withdrawn["receiver"]
            if prior["receipt"]:
                [receipt]=n["receiver"];response=n["result"]["response"];historical=prior["delivery"]["response"]
                assert len(receipt["body"]["prompt"])==1022 and receipt==prior["receipt"]
                assert n["transport"]==posts and len(receipt["body"]["prompt"])+receipt["body"]["n_predict"]==1024
                assert slot.body_hash(receipt["body"])==n["result"]["body_sha256"]==receipt["sha256"]
                assert response["prompt"]==historical["prompt"] and response["generation_settings"]==historical["generation_settings"]
                assert response["content"]==historical["content"] and response["stop"] and response["stop_type"]=="eos"
                assert response["tokens_evaluated"]==1022 and response["tokens_predicted"]==2 and response["truncated"]==(not opted)
                observed[k]=dict(authorized_and_native_posts=2,actual_input=1022,generated=2,stop=response["stop_type"],truncated=response["truncated"])
            else:
                assert n["error_type"]=="ValueError" and n["error"]=="Context exceeds the authorized token budget"
                assert not n["receiver"] and not n["transport"] and min(v for k,v in cell["rendering"].items() if k.endswith("_tokens"))==1023
                observed[k]=dict(authorized_and_native_posts=0,shortest_input=1023)
        assert set(observed)==set(reg["controls"])
        challenges=run["direct_host_guard"]
        assert {(v["input_tokens"],v["output"]) for v in challenges}==({(1023,2),(1,3)} if opted else set())
        for v in challenges:
            o=v["observation"];assert o["error_type"]=="ValueError" and not o["transport"] and not o["receiver"]
        runs[selection]=dict(controls=observed,withdrawals=len(observed),direct_prepost_denials=len(challenges),capacity_queries=len(props))
    assert set(runs)=={"default","environment","parameter"}
    return immutable(AREA/"independent-review.json",dict(program=ref(Path(__file__)),completed=ref(AREA/"end.json"),archive=reg["archive"],
        component=reg["component"],independent_install=own,inventory_members=len(files),changed=changed,source_tokenizer_unchanged=True,
        incidence=runs,prior_slot_measurement=reg["prior"],smoke=end["raw"],
        scope="The 1024/1280 slot readings are from the preceding sealed host experiment. The installed smoke test validates each actual choice option, observes the opt-in /props guard and captures real inference and refusal traffic."))


if __name__=="__main__":print(verify())
