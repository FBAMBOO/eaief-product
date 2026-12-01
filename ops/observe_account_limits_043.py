"""Read the real offline client's own account and quota status in a clean, loopback-only namespace."""
import json
import os
from pathlib import Path
import subprocess
import sys


def client():
    os.setgroups([])
    os.setgid(61342)
    os.setuid(61342)
    os.chdir("/work")
    profile=Path(os.environ["CODEX_HOME"])
    assert not profile.exists()
    profile.mkdir()
    interfaces=[s.partition(":")[0].strip() for s in Path("/proc/net/dev").read_text().splitlines()[2:]]
    assert interfaces==["lo"]
    transcript=[]
    with subprocess.Popen(["/tool/codex","app-server"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,text=True) as process:
        def send(message):
            process.stdin.write(json.dumps(message)+"\n")
            process.stdin.flush()
        def call(number,method,params):
            request=dict(id=number,method=method,params=params)
            send(request)
            for line in process.stdout:
                reply=json.loads(line)
                if reply.get("id")==number and "method" not in reply:
                    transcript.append(dict(request=request,response=reply))
                    return
            raise RuntimeError("Client closed before replying to "+method)
        try:
            call(1,"initialize",{"clientInfo":{"name":"eaief-local-audit","version":"1"}})
            send(dict(method="initialized",params={}))
            call(2,"account/read",{"refreshToken":False})
            call(3,"account/rateLimits/read",{})
        finally:
            process.terminate()
            process.wait(timeout=12)
    version=subprocess.check_output(["/tool/codex","--version"],text=True).strip()
    print(json.dumps(dict(version=version,uid=os.getuid(),interfaces=interfaces,
                          initial_profile_present=False,transcript=transcript)))


def study(execute):
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from run_codex_mcp_039 import ASSETS,JAIL,mounted,now
    from verify_system_reuse import OUT,checked,read,ref
    from verify_system_root_causes_025 import immutable
    from tempfile import TemporaryDirectory
    from hashlib import file_digest
    area=OUT.parent/"remediation-043/offline-account/002"
    old=ref(OUT.parent/"remediation-039/codex-mcp/run/001/registration.json")
    reg=area/"registration.json"
    assets={}
    for k in ("codex","runtime.tgz"):
        with (ASSETS/k).open("rb") as f:
            assets[k]=file_digest(f,"sha256").hexdigest()
    recorded=read(checked(read(checked(old))["supply"]))["components"]
    assert all(v in json.dumps(recorded) for v in assets.values())
    protocol=immutable(reg,dict(registered=read(reg)["registered"] if reg.exists() else now(),
        program=ref(Path(__file__).resolve()),sandbox=ref(JAIL),supply=old,assets=assets,
        earlier_startup=ref(area.parent/"attempt-001/failure.json"),earlier_driver=ref(area.parent/"attempt-001/as-run.py"),
        expected="Read own account and published limits with no account sign-in, no thread and no model turn. Retain a refusal or unknown result explicitly."))
    raw=area/"observations.json"
    if execute and not raw.exists():
        with TemporaryDirectory(prefix="eaief-private-account-") as tmp:
            args=["wsl","-d","docker-desktop","--","unshare","-m","-n","-p","-i","-u","-f","--kill-child",
                  "sh",*map(mounted,(JAIL,ASSETS,Path(__file__).resolve(),Path(tmp).resolve())),"self"]
            proc=subprocess.run(args,capture_output=True,timeout=80,check=True)
            observation=json.loads(proc.stdout)
        immutable(raw,dict(protocol=protocol,finished=now(),observation=observation))
    evidence=ref(raw)
    result=read(checked(evidence))
    a=result["observation"]
    assert result["protocol"]==protocol and a["uid"]==61342 and a["interfaces"]==["lo"] and not a["initial_profile_present"]
    init,account,quota=a["transcript"]
    assert [r["request"]["method"] for r in (init,account,quota)]==["initialize","account/read","account/rateLimits/read"]
    assert a["version"]=="codex-cli 0.172.0" and "result" in init["response"]
    assert account["response"]["result"]["account"] is None
    assert "error" in quota["response"] and quota["response"]["error"]["code"]!=-32601
    return immutable(area/"independent-review.json",dict(program=ref(Path(__file__).resolve()),registration=protocol,
        observations=evidence,client=a["version"],account=None,hosted_quota=None,quota_reply=quota["response"],
        model_turns=0,scope="The registered vendor client could report account state but could not supply a hosted account quota from this isolated profile."))


if __name__=="__main__":
    if sys.argv[1:2]==["client"]:
        client()
    else:
        print(study(sys.argv[1:]==["run"]))
