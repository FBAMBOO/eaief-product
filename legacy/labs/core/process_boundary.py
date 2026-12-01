"""Two PSF clean installs, pinned command bytes, restricted-token ACL and durable retry."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
from zipfile import ZipFile

import win32api
import win32con
import win32event
import win32process
import win32security

archive=Path(sys.argv[1]).resolve()
out=Path(sys.argv[2]);out.mkdir(parents=True,exist_ok=False)
pin="90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
assert sha(archive)==pin
program=Path(__file__).with_name("worker.py")
system_path=Path(os.environ["SystemRoot"])/"System32"
who=win32security.OpenProcessToken(win32api.GetCurrentProcess(),win32con.TOKEN_ALL_ACCESS)
owner=win32security.ConvertSidToStringSid(win32security.GetTokenInformation(who,win32security.TokenUser)[0])
low=win32security.CreateRestrictedToken(who,win32security.DISABLE_MAX_PRIVILEGE,[],[],[])
win32security.SetTokenInformation(low,win32security.TokenIntegrityLevel,
    (win32security.ConvertStringSidToSid("S-1-16-4096"),win32security.SE_GROUP_INTEGRITY))
records=[]
def grant(path,*entries):
    subprocess.run([system_path/"icacls.exe",path,*entries],check=True,stdout=subprocess.DEVNULL)
with tempfile.TemporaryDirectory(prefix="eaief-closed-") as td:
    root=Path(td)
    grant(root,"/grant","*S-1-5-32-545:(OI)(CI)(RX)")
    guard=root/"protected.txt";guard.write_text("synthetic",encoding="ascii")
    grant(guard,"/inheritance:r","/grant:r","*"+owner+":F")
    scratch=root/"write";scratch.mkdir()
    grant(scratch,"/setintegritylevel","(OI)(CI)L")
    code=root/"worker.py";shutil.copy(program,code)
    shutil.copy(program.with_name("native_images.py"),root/"native_images.py")
    print("bounded synthetic offline command",flush=True)
    inventories=[]
    for k in ("install-a","install-b"):
        d=root/k
        with ZipFile(archive) as z:z.extractall(d)
        inventories.append({p.relative_to(d).as_posix():sha(p) for p in sorted(d.rglob("*")) if p.is_file()})
    assert inventories[0]==inventories[1]
    (out/"runtime-files.json").write_text(json.dumps(inventories,indent=2),"utf8")
    def admitted(exe, expected_digest, expected_abi):
        if sha(exe)!=expected_digest or sha(code)!=sha(program):
            return False
        observed=subprocess.check_output([exe,"-I","-B","-c","import sys; print(sys.implementation.cache_tag)"],text=True).strip()
        return observed==expected_abi
    negative={
        "wrong_abi":admitted(root/"install-a/python.exe",inventories[0]["python.exe"],"cpython-313"),
        "wrong_exe_digest":admitted(root/"install-a/python.exe","0"*64,"cpython-314")
    }
    assert not any(negative.values())
    for label,token,folder in (("same-identity",who,"install-a"),("restricted",low,"install-a"),("restarted",low,"install-b")):
        exe=root/folder/"python.exe"
        if sys.implementation.cache_tag!="cpython-312":raise ValueError("launcher ABI")
        if not admitted(exe,inventories[0]["python.exe"],"cpython-314"):raise ValueError("ABI or command hash mismatch")
        report=scratch/(label+".json")
        ledger=scratch/("normal.txt" if label=="same-identity" else "restricted.txt")
        argv=[str(x) for x in [exe,"-I","-B",code,guard,ledger,report,label]]
        startup=win32process.STARTUPINFO()
        env={"SystemRoot":os.environ["SystemRoot"],"TEMP":str(scratch),"TMP":str(scratch),"PATH":str(system_path)}
        proc,thread,pid,_=win32process.CreateProcessAsUser(token,str(exe),subprocess.list2cmdline(argv),None,None,False,0x08000000,env,str(root),startup)
        try:
            actual=win32security.OpenProcessToken(proc,win32con.TOKEN_QUERY)
            integrity=win32security.ConvertSidToStringSid(win32security.GetTokenInformation(actual,win32security.TokenIntegrityLevel)[0])
            restricted=integrity=="S-1-16-4096"
            assert win32event.WaitForSingleObject(proc,15000)==0
            status=win32process.GetExitCodeProcess(proc)
            if status:raise RuntimeError((label,status))
            seen=json.loads(report.read_bytes())
            assert (seen["pid"],seen["marker_write"],seen["loopback_bind"],seen["durable"],seen["abi"])==(pid,not restricted,False,["fixed-request"],"cpython-314")
            for image in seen["loaded_images"]:
                image["sha256"]=sha(Path(image["path"]))
            if label=="same-identity":
                replay=json.loads(report.with_suffix(".again.json").read_bytes())
                assert replay["pid"]==pid and replay["durable"]==seen["durable"]
                seen["in_process_replay"]=dict(pid=replay["pid"],durable=replay["durable"])
            records.append(dict(label=label,os_low_integrity=restricted,integrity_sid=integrity,exit=status,**seen))
        finally:thread.Close();proc.Close()
    assert records[0]["os_low_integrity"] is False and all(r["os_low_integrity"] for r in records[1:])
    (out/"checks.json").write_text(json.dumps(dict(psf_archive=pin,source_sha256=sha(program),profiles_equal=True,wrong_configuration_started=negative,checks=records),indent=2),"utf8")
