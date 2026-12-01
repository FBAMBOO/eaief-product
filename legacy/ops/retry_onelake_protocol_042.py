"""Repeat the sealed DFS lab with explicit loopback name resolution inside its new root filesystem."""
from hashlib import file_digest
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile,ZIP_DEFLATED

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_onelake_protocol_042 import AREA,ASSETS,PRIOR,RUNTIME,checked,immutable,mounted,now,read,ref


def run(attempt):
    assert len(attempt)==3 and attempt.isdigit() and int(attempt)>=2
    out=AREA/attempt;out.mkdir(exist_ok=True)
    if (out/"end.json").exists():return ref(out/"end.json")
    prior=ref(AREA/"001/end.json");end=read(checked(prior));old=read(checked(end["registration"]))
    assert end["code"]!=0 and "8443 did not become ready" in (AREA/"001/worker.log").read_text(encoding="utf8")
    for name,data in read(checked(old["supply"]))["components"].items():
        with (ASSETS/name).open("rb") as binary:assert file_digest(binary,"sha256").hexdigest()==data["binary_sha256"]
    with (RUNTIME/"runtime.tgz").open("rb") as binary:assert file_digest(binary,"sha256").hexdigest()==old["runtime_sha256"]
    guest=out/"probe.py";base=checked(old["guest"]).read_text(encoding="utf8")
    marker='env=dict(os.environ,PORT="8443"'
    assert base.count(marker)==1
    base=base.replace(marker,'env=dict(os.environ,HOST="127.0.0.1",PORT="8443"')
    base=base.replace("stderr=subprocess.DEVNULL","stderr=open('/work/local-errors','ab')")
    marker='    raise RuntimeError(f"Local service {port} did not become ready")'
    assert base.count(marker)==1
    base=base.replace(marker,'''    errors=Path("/work/local-errors").read_text(errors="replace").lower()
    categories=[s for s in ("permission denied","no such file","invalid","unrecognized","failed","address already in use","unknown","refused","config","issuer","tls","sqlite","listen","localhost","missing","no such host") if s in errors]
    raise RuntimeError(f"Local service {port} did not become ready; private stderr keywords: {categories}")''')
    guest.write_text(base,encoding="utf8",newline="\n")
    jail=out/"isolated.sh";base=checked(old["jail"]).read_text(encoding="utf8");marker='cp "$4" "$root/probe.py"'
    assert base.count(marker)==1
    jail.write_text(base.replace(marker,marker+'\necho "127.0.0.1 localhost" > "$root/etc/hosts"'),encoding="utf8",newline="\n")
    reg=immutable(out/"registration.json",dict(old,registered=now(),prior_failure=prior,
        program=ref(Path(__file__).resolve()),guest=ref(guest),jail=ref(jail),
        correction="The identity service defaults to binding the name localhost. Provide that name inside this isolated root filesystem and bind its advertised local test listener numerically."))
    start=now()
    with TemporaryDirectory(prefix="eaief-dfs-input-") as tmp:
        inputs=Path(tmp).resolve()/"tables.zip";root=(PRIOR/"receiver/tables").resolve()
        with ZipFile(inputs,"x",compression=ZIP_DEFLATED) as z:
            for item in old["inputs"]:
                target=checked(item);z.write(target,target.relative_to(root).as_posix())
        argv=["wsl","-d","docker-desktop","--","unshare","-m","-n","-p","-i","-u","-f","--kill-child","sh",
              *map(mounted,[jail,RUNTIME/"runtime.tgz",ASSETS,inputs,guest,out])]
        result=subprocess.run(argv,capture_output=True,timeout=170)
    (out/"worker.log").write_bytes(result.stdout+result.stderr)
    return immutable(out/"end.json",dict(registration=reg,started=start,finished=now(),code=result.returncode,
        raw=[ref(p) for p in sorted(out.iterdir()) if p.is_file() and p.name!="registration.json"]))


if __name__=="__main__":print(run(sys.argv[1]))
