"""Observe ordinary, scoped 024 legacy reads through Windows process counters and directory notifications."""
from contextlib import closing,contextmanager
import ctypes
from ctypes import wintypes
from datetime import datetime,timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"evidence/system-revision/005"
AREA=BASE/"remediation-040/legacy-os-audit"
SELF=Path(__file__).resolve()
TEMP=Path(os.environ["LOCALAPPDATA"])/"Temp"
DLL=ctypes.WinDLL("kernel32",use_last_error=True)
NAMES=("read_ops","write_ops","other_ops","read_bytes","write_bytes","other_bytes")
FILTER=0x1|0x2|0x4|0x8|0x10


class IO(ctypes.Structure):
    _fields_=[(n,ctypes.c_ulonglong) for n in NAMES]


def api(name,result,*args):
    f=getattr(DLL,name);f.argtypes=args;f.restype=result
    return f


current=api("GetCurrentProcess",wintypes.HANDLE)
get_io=api("GetProcessIoCounters",wintypes.BOOL,wintypes.HANDLE,ctypes.POINTER(IO))
first=api("FindFirstChangeNotificationW",wintypes.HANDLE,wintypes.LPCWSTR,wintypes.BOOL,wintypes.DWORD)
wait=api("WaitForSingleObject",wintypes.DWORD,wintypes.HANDLE,wintypes.DWORD)
close_watch=api("FindCloseChangeNotification",wintypes.BOOL,wintypes.HANDLE)
mod=api("GetModuleHandleW",wintypes.HMODULE,wintypes.LPCWSTR)
module_name=api("GetModuleFileNameW",wintypes.DWORD,wintypes.HMODULE,wintypes.LPWSTR,wintypes.DWORD)
now=lambda:datetime.now(timezone.utc).isoformat()
read=lambda p:json.loads(p.read_bytes())
digest=lambda p:sha256(p.read_bytes()).hexdigest()


def counters():
    values=IO()
    if not get_io(current(),ctypes.byref(values)):raise ctypes.WinError(ctypes.get_last_error())
    return {n:getattr(values,n) for n in NAMES}


@contextmanager
def watch(folder):
    handle=first(str(folder.resolve()),True,FILTER)
    if handle in (None,ctypes.c_void_p(-1).value):raise ctypes.WinError(ctypes.get_last_error())
    try:
        def poll(ms):
            r=wait(handle,ms)
            if r not in (0,258):raise ctypes.WinError(ctypes.get_last_error())
            return r
        yield poll
    finally:
        if not close_watch(handle):raise ctypes.WinError(ctypes.get_last_error())


def loaded_image(name):
    handle=mod(name)
    if not handle:return None
    buf=ctypes.create_unicode_buffer(32768)
    if not module_name(handle,buf,len(buf)):raise ctypes.WinError(ctypes.get_last_error())
    p=Path(buf.value).resolve()
    return dict(path=str(p),sha256=digest(p))


def worker(home,db,target):
    state=read(AREA/"registration.json");token=sys.stdin.read()
    observed=set();active=True
    def audit(event,args):
        if active and event=="open" and isinstance(args[0],str) and isinstance(args[1],str) and "r" in args[1]:
            p=Path(args[0])
            if p.is_absolute() and p.is_relative_to(home/".runtime/verified/F11/contracts"):observed.add(p)
    sys.addaudithook(audit)
    sys.path.insert(0,str(home/"src"))
    from eaief.registry import TypeRegistry
    actor=TypeRegistry(home/".runtime/verified/F11/contracts",db,token)
    events=[]
    for name in ("read","preview"):
        op=getattr(actor,name);started=now();before=counters()
        output=op(state["object_id"],1)
        after=counters();ended=now()
        events.append(dict(operation=name,before=before,after=after,started=started,ended=ended,output=output))
    active=False
    product={}
    for key,instance in tuple(sys.modules.items()):
        src=getattr(instance,"__file__",None)
        if src and (key=="eaief" or key.startswith("eaief.")):
            p=Path(src).resolve();assert p.is_relative_to(home/"src")
            product[p.relative_to(home).as_posix()]=digest(p)
    runtime={name:info for name in ("python.exe","python314.dll","_sqlite3.pyd","sqlite3.dll") if (info:=loaded_image(name))}
    contracts={p.relative_to(home).as_posix():digest(p) for p in observed if p.is_file()}
    data=dict(pid=os.getpid(),registration_sha256=digest(AREA/"registration.json"),db_sha256=digest(db),
              model="Windows GetProcessIoCounters",operations=events,package_modules=product,read_contracts=contracts,loaded_runtime=runtime)
    with target.open("x",encoding="utf8") as out:json.dump(data,out,ensure_ascii=False,sort_keys=True,indent=2)


def run():
    sys.path[:0]=[str(SELF.parent),str(ROOT/"tests/reference_revision/f4")]
    import candidate_env
    from verify_system_reuse import checked,ref
    from verify_system_root_causes_025 import immutable
    old=BASE/"remediation-037/node-work/legacy-recovery/retry-001"
    prior=ref(old/"independent-review.json");end=read(checked(read(checked(prior))["execution"]))
    p=read(checked(end["registration"]));fixture=end["stages"][1]["database"]
    registration=AREA/"registration.json"
    reg=immutable(registration,dict(registered_at=read(registration)["registered_at"] if registration.exists() else now(),
        driver=ref(SELF),verifier=ref(SELF.with_name("verify_legacy_os_io_040.py")),candidate=p["candidate"],object_id=p["object_id"],
        dataset=fixture,prior=prior,old_execution=ref(old/"end.json"),proposal=p["proposal"],directory_filter=FILTER,
        rule="Normal authorized read and preview of the same legal v1 registry before and after SQLite online backup. Snapshot process read/write I/O per call, monitor file/directory names, attributes, size and last-write throughout each cold service process. Verify live package module paths and reference contracts. Positive controls use a disposable sibling directory. Aggregate process counters are not per-file counts. Scoped audit only."))
    result=AREA/"end.json"
    if result.exists():return ref(result)
    start=now();token=secrets.token_urlsafe(32);ttl=int(time())+3600
    service=TEMP/"e3q11a/service/python.exe";records=[]
    with TemporaryDirectory(prefix="eaief-legal-os-audit-",ignore_cleanup_errors=True) as tmp:
        root=Path(tmp).resolve();cal=root/"counter-calibration";cal.mkdir()
        pulse=cal/"counter-pulse.bin"
        with watch(cal) as poll:
            initial=poll(0);c0=counters()
            with pulse.open("xb",buffering=0) as stream:
                stream.write(b"independent-audit-control");os.fsync(stream.fileno())
            c1=counters();content=pulse.read_bytes();c2=counters()
            assert content==b"independent-audit-control"
            pulse.unlink()
            positive=poll(1500)
        calobs=dict(initial=initial,after_create_read_remove=positive,c0=c0,c1=c1,c2=c2,size=len(content))
        assert initial==258 and positive==0 and c1["write_bytes"]>=c0["write_bytes"]+len(content) and c2["read_bytes"]>=c1["read_bytes"]+len(content)
        home=root/"app";home.mkdir();candidate_env.CANDIDATE=checked(p["candidate"]);candidate_env.stage(home,"trial")
        stores=[AREA/d/"registry.sqlite" for d in ("source","restored")]
        for file in stores:file.parent.mkdir()
        shutil.copyfile(checked(fixture),stores[0])
        with closing(sqlite3.connect(stores[0])) as db,db:
            principal=("SIM","SIM:operator","schema_steward","SIM")
            assert list(db.execute("SELECT DISTINCT tenant,actor,role,environment FROM session_binding WHERE actor=?",(principal[1],)))==[principal]
            db.execute("INSERT INTO session_binding VALUES(?,?,?,?,?,?)",(sha256(token.encode()).hexdigest(),*principal,ttl))
            assert db.execute("UPDATE resource_grant SET expires=? WHERE tenant=? AND actor=? AND resource=? AND operation IN ('read','migrate')",
                              (ttl,*principal[:2],p["object_id"])).rowcount==2
            assert db.execute("UPDATE ref_reader SET expires=? WHERE tenant=? AND actor=?",(ttl,*principal[:2])).rowcount>0
        for i,dbfile in enumerate(stores):
            if i:
                with closing(sqlite3.connect(stores[0].as_uri()+"?mode=ro",uri=True)) as a,closing(sqlite3.connect(dbfile)) as b:a.backup(b)
            target=AREA/f"process-{i}.json";before=digest(dbfile)
            with watch(dbfile.parent) as poll:
                start_watch=now();initial=poll(0)
                work=subprocess.run([service,"-I","-B","-X","utf8",SELF,"worker",home,dbfile,target],cwd=root,input=token.encode(),capture_output=True)
                status=poll(300);stop_watch=now()
            if work.returncode:
                raise RuntimeError(work.stderr.decode("utf8",errors="replace"))
            records.append(dict(index=i,database=ref(dbfile),before=before,after=digest(dbfile),
                initial=initial,after_worker=status,watch_started=start_watch,watch_ended=stop_watch,
                observed=ref(target),final_names=sorted(x.name for x in dbfile.parent.iterdir())))
    return immutable(result,dict(registration=reg,started=start,ended=now(),cases=records,calibration=calobs))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(*(Path(v).resolve() for v in sys.argv[2:]))
    else:print(run())
