"""Observe normal read-only role directories in both supported component modes of an exact package."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys
from tempfile import gettempdir
from uuid import uuid4
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[2]


def run(candidate,mode,validator,output,root):
    exposure=runpy.run_path(str(ROOT/"tests/system/isolated_role_directory.py"))["VIEW_USERS"]
    expected={}
    for name,principals in exposure.items():
        for who in principals.split():
            expected.setdefault(who,set()).add(name)
    assert root.parent==Path(gettempdir()).resolve() and root.name.startswith("eav-")
    with ZipFile(candidate) as stream:
        inventory=json.loads(stream.read("inventory.json"))
        for name,digest in inventory.items():
            dest=(root/name).resolve()
            assert dest.is_relative_to(root)
            buf=stream.read(name)
            assert sha256(buf).hexdigest()==digest
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_bytes(buf)
    workspace=runpy.run_path(str(root/"integrations/20261130/context-inspector/workspace.py"))
    paths=workspace["defaults"]()
    paths.update(inputs=ROOT/".runtime/verified",validator_python=validator)
    work=root/"trial"
    work.mkdir()
    rows=[]
    with workspace["running"](work,paths,reviewed=mode=="reviewed") as (state,_,_,_):
        from eaief.ui.__main__ import http
        assert set(state["actors"])==set(expected)
        for actor in sorted(expected):
            token=state["actors"][actor]
            status,raw,_=http(state["port"],token,"/api/views")
            directory=json.loads(raw)
            views=[e["id"] for e in directory["views"]]
            assert status==200 and directory["principal"]["actor"]==actor and set(views)==expected[actor]
            inspections=[]
            for view in sorted(views):
                status,body,_=http(state["port"],token,"/api/views/"+view)
                parsed=json.loads(body)
                assert status==200 and parsed["descriptor"]["id"]==view and isinstance(parsed["items"],list)
                inspections.append(dict(view=view,http_status=status,sha256=sha256(body).hexdigest()))
            rows.append(dict(actor=actor,role=directory["principal"]["role"],views=inspections))
    proof=dict(candidate=sha256(candidate.read_bytes()).hexdigest(),producer="Codex /root/formalchange",
       checked=datetime.now(timezone.utc).isoformat(),source=sha256(Path(__file__).read_bytes()).hexdigest(),
       mode=mode,principals=rows,members_verified=len(inventory),network="loopback",temporary_copy=root.as_posix())
    with output.open("x",encoding="utf8") as stream:
        json.dump(proof,stream,ensure_ascii=False,indent=2)
    print(mode,len(rows),sum(len(r["views"]) for r in rows))
    return root


if __name__=="__main__":
    import os
    import shutil
    import stat
    mode=sys.argv[2]
    assert mode in {"reviewed","current"}
    # Windows releases the package handles when the read-only service process exits.
    if len(sys.argv)==6:
        run(Path(sys.argv[1]),mode,Path(sys.argv[3]),Path(sys.argv[4]),Path(sys.argv[5]).resolve())
    else:
        import subprocess
        target=Path(gettempdir()).resolve()/("eav-"+uuid4().hex[:10])
        assert target.parent==Path(gettempdir()).resolve() and target.name.startswith("eav-")
        target.mkdir(mode=0o755)
        def writable(fn,path,_):
            os.chmod(path,stat.S_IWRITE)
            fn(path)
        try:
            subprocess.run([sys.executable,"-I","-B","-X","utf8",__file__,*sys.argv[1:],str(target)],check=True)
        finally:
            shutil.rmtree(target,onerror=writable)
