"""Measure startup, true browser attach, OS interrupt and native retirement on a clean Windows install."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import gettempdir, TemporaryDirectory
from threading import Event, Thread
import time
from zipfile import ZipFile

import psutil

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(Path(__file__).resolve().parent),str(ROOT/"ops")]
from workspace_launcher import save, wait_for
from reference_dispatch import RUN, ref


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def existing(process):
    try:
        return abs(psutil.Process(process["pid"]).create_time()-process["birth"])<.01
    except psutil.NoSuchProcess:
        return False


def observe_tree(root,done,processes,clusters):
    while not done.is_set():
        try:children=psutil.Process(root).children(recursive=True)
        except psutil.NoSuchProcess:return
        for process in children:
            try:
                name=process.name().lower()
                if name not in {"python.exe","powershell.exe","pg_ctl.exe","initdb.exe","postgres.exe","msedge.exe"}:
                    continue
                processes.setdefault(process.pid,dict(pid=process.pid,ppid=process.ppid(),name=name,birth=process.create_time()))
                if name in {"pg_ctl.exe","initdb.exe"}:
                    args=process.cmdline()
                    if "-D" in args:
                        data=Path(args[args.index("-D")+1]).resolve()
                        if data.parent.name.startswith("eaief-f2-pg-") and data.name=="data":clusters.add(data)
            except (psutil.NoSuchProcess,psutil.AccessDenied,IndexError):
                continue
        done.wait(.09)


def hidden():
    opts=subprocess.STARTUPINFO()
    opts.dwFlags|=subprocess.STARTF_USESHOWWINDOW
    opts.wShowWindow=subprocess.SW_HIDE
    return opts


def run(release,variant,prestop=False):
    temp=Path(gettempdir()).resolve()
    root=RUN/"launcher-shutdown-regression"
    stage=Path((root/"stage-location.txt").read_text("utf8")) if release=="013" else RUN/"reference-product-012"
    package=stage/"EAIEF-REF.zip"
    out=root/os.environ.get("EAIEF_LAUNCH_RESULT_GROUP",release)/(variant+"-source-stopped" if prestop else variant)
    out.mkdir(parents=True,exist_ok=False)
    service=temp/"e3q11a/service/python.exe"
    probe=Path(__file__).with_name("workspace_launcher.py").resolve()
    browser_cmd='"'+Path(sys.executable).as_posix()+'" -I -B -X utf8 "'+probe.as_posix()+'" --browser "%s"'
    env={**os.environ,"BROWSER":browser_cmd,"PYTHONUTF8":"1","EAIEF_LAUNCHER_QA_RECEIPT":str(out/"browser.json")}
    pattern="eaief-workspace-*" if variant=="registered" else "eaief-isolated-workspace-*"
    temps={p.resolve() for p in temp.glob(pattern) if p.is_dir()}
    with TemporaryDirectory(prefix="eaief-launch-regression-") as home:
        work=Path(home).resolve()
        app=work/"app"
        with ZipFile(package) as z:
            inventory=z.read("inventory.json")
            members=json.loads(inventory)
            for name,pin in members.items():
                dest=(app/name).resolve();raw=z.read(name)
                assert dest.is_relative_to(app) and sha256(raw).hexdigest()==pin
                dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(raw)
        inputs=[ROOT.parent/n for n in ("EAIEF_product-development-specification_F2-E3_G1-r1_zh.zip","EAIEF_F2_E3_zh.zip")]
        verified=subprocess.run([sys.executable,"-I","-B",str(app/"ops/unpack.py"),*map(str,inputs),str(app/".runtime/verified")],
                                capture_output=True,timeout=100,startupinfo=hidden())
        assert verified.returncode==0,verified.stderr
        paths=dict(service_python=service,validator_python=Path(sys.executable),inputs=app/".runtime/verified",
                   pg_bin=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",dbt_python=temp/"e3q11c/dbt/python.exe",
                   query_python=temp/"e3q11a/dbt/python.exe",packages=temp/"eaief_e2_reportviewer_packages",schemas=temp/"eaief-e3-rdl-schema-1125")
        confdir=work/"runtime";confdir.mkdir();config=confdir/"relative.json"
        relative={k:os.path.relpath(v,confdir) for k,v in paths.items()}
        assert all((confdir/value).resolve()==paths[k].resolve() for k,value in relative.items());save(config,relative)
        args=["powershell.exe","-NoProfile","-File",str(app/"ops/open_workspace.ps1")]
        opts,actor,view=(["-RuntimeConfig",str(config)],"task-requester","U01") if variant=="registered" else (["-IsolatedDevelopment"],"context-requester","U04")
        session=work/"protected.session"
        flags=[*args,*opts,"-Actor",actor,"-View",view,"-SessionFile",str(session)]
        if variant=="registered":
            bad=confdir/"bad.json";save(bad,{k:v for k,v in relative.items() if k!="schemas"})
            invalid=subprocess.run([*args,"-RuntimeConfig",str(bad),"-SessionFile",str(session)],capture_output=True,env=env,startupinfo=hidden(),timeout=25)
            assert invalid.returncode!=0 and b"Runtime configuration must provide exactly" in invalid.stderr and not session.exists()
            save(out/"rejected-configuration.json",dict(missing="schemas",exit=invalid.returncode,no_session=True,
                 error="Runtime configuration must provide exactly the registered fields"))
            if release=="013":
                missing_bin=work/"missing-native-tools";missing_bin.mkdir()
                save(bad,{**relative,"pg_bin":os.path.relpath(missing_bin,confdir)})
                invalid=subprocess.run([*args,"-RuntimeConfig",str(bad),"-SessionFile",str(session)],capture_output=True,env=env,startupinfo=hidden(),timeout=50)
                (out/"native-failure-stderr.txt").write_bytes(invalid.stderr)
                assert invalid.returncode!=0 and b"FileNotFoundError" in invalid.stderr and b"initdb" in invalid.stderr and b"Fatal Python error" not in invalid.stderr and not session.exists()
                save(out/"native-failure.json",dict(cause="Provisioned empty PG directory could not run initdb",exit=invalid.returncode,
                     no_session=True,stderr_sha256=digest(out/"native-failure-stderr.txt")))
        save(out/"installation.json",dict(at=datetime.now(timezone.utc).isoformat(),candidate_sha256=digest(package),native_path=str(app),
             validated_members=len(members),inventory_sha256=sha256(inventory).hexdigest(),launcher_sha256=digest(app/"ops/open_workspace.py"),
             signed_source={f.name:digest(f) for f in inputs},tools={k:str(v) for k,v in paths.items()},
             setting="explicit relative paths" if opts[0]=="-RuntimeConfig" else "product runtime defaults"))
        with (out/"stdout.log").open("wb") as stdout,(out/"stderr.log").open("wb") as stderr:
            proc=subprocess.Popen(flags,cwd=work,env=env,stdin=subprocess.DEVNULL,stdout=stdout,stderr=stderr,
                                  startupinfo=hidden(),creationflags=subprocess.CREATE_NEW_CONSOLE)
        processes={};clusters=set();done=Event()
        monitor=Thread(target=observe_tree,args=(proc.pid,done,processes,clusters));monitor.start()
        try:
            assert wait_for(out/"browser.json",proc,220),(release,variant,"browser startup",proc.poll())
            first=json.loads((out/"browser.json").read_text("utf8"))
            attached=subprocess.run(flags,cwd=work,env=env,startupinfo=hidden(),capture_output=True,timeout=70)
            assert attached.returncode==0 and json.loads((out/"browser-attach.json").read_text("utf8"))["port"]==first["port"]
            assert first["view"]==view and session.exists()
            domains={p.resolve() for p in temp.glob(pattern) if p.is_dir()}-temps
            ids=[]
            for data in sorted(clusters):
                stamp=(data/"postmaster.pid").read_text(encoding="utf8").splitlines()
                pg=psutil.Process(int(stamp[0]))
                assert pg.name().lower()=="postgres.exe"
                row=dict(path=str(data),pid=pg.pid,birth=pg.create_time(),port=int(stamp[3]))
                processes[pg.pid]=dict(pid=pg.pid,name="postgres.exe",ppid=pg.ppid(),birth=pg.create_time())
                ids.append(row)
            assert domains and ids
            save(out/"before-close.json",dict(parent=proc.pid,clusters=ids,workspace_directories=[str(p) for p in sorted(domains)],
                 protected_session=str(session),loopback_port=first["port"],processes=list(processes.copy().values())))
            import ctypes
            from ctypes import wintypes
            kernel=ctypes.WinDLL("kernel32",use_last_error=True)
            kernel.OpenProcess.argtypes=(wintypes.DWORD,wintypes.BOOL,wintypes.DWORD)
            kernel.OpenProcess.restype=wintypes.HANDLE
            kernel.GetExitCodeProcess.argtypes=(wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD))
            kernel.WaitForSingleObject.argtypes=(wintypes.HANDLE,wintypes.DWORD)
            kernel.CloseHandle.argtypes=(wintypes.HANDLE,)
            chain=[("powershell",proc.pid)]
            for native in psutil.Process(proc.pid).children(recursive=True):
                try:
                    if native.name().lower()=="python.exe" and any(Path(arg).name=="open_workspace.py" for arg in native.cmdline()):
                        chain.append(("worker" if "--workspace-worker" in native.cmdline() else "supervisor",native.pid))
                except psutil.NoSuchProcess: pass
            held=[(role,pid,kernel.OpenProcess(0x100000|0x1000,False,pid)) for role,pid in chain]
            assert all(z[2] for z in held)
            if prestop:
                # Only this launch tree's observed ephemeral cluster is retired to test a real cleanup failure.
                selected=ids[0]
                before=subprocess.run([str(paths["pg_bin"]/"pg_ctl.exe"),"-D",selected["path"],"-m","fast","-w","stop"],capture_output=True,timeout=35,startupinfo=hidden())
                assert before.returncode==0 and not existing(selected)
                save(out/"deliberate-source-stop.json",dict(at=datetime.now(timezone.utc).isoformat(),source=selected,prior_stop_exit=before.returncode,stdout=before.stdout.decode("utf8","replace")))
            signaled=subprocess.run([sys.executable,"-I","-B",str(probe),"--interrupt",str(proc.pid)],capture_output=True,timeout=12)
            assert signaled.returncode==0,signaled.stderr
            code=proc.wait(timeout=70)
            native_exits={}
            for role,pid,handle in held:
                try:
                    assert kernel.WaitForSingleObject(handle,30000)==0,(role,pid)
                    final=wintypes.DWORD()
                    assert kernel.GetExitCodeProcess(handle,ctypes.byref(final))
                    native_exits[role]=dict(pid=pid,exit=final.value)
                finally: kernel.CloseHandle(handle)
            save(out/"native-exits.json",native_exits)
            until=time.monotonic()+60
            while time.monotonic()<until and (session.exists() or any(p.exists() for p in domains)
                    or any(existing(row) for row in ids) or any(p.parent.exists() for p in clusters)):
                time.sleep(.3)
            with closing(socket.socket()) as sock:
                sock.settimeout(2);closed=sock.connect_ex(("127.0.0.1",first["port"]))!=0
            stderr=(out/"stderr.log").read_text(encoding="utf8",errors="replace")
            live=[p for p in processes.copy().values() if existing(p)]
            assert closed and not session.exists() and all(not row.exists() for row in domains) and not any(existing(row) for row in ids)
            assert all(not p.parent.exists() for p in clusters) and not [p for p in live if p["name"]!="msedge.exe"],live
            save(out/"after-close.json",dict(exit=code,listener_closed=closed,session_removed=True,
                 private_workspace_removed=True,pg_data_and_private_root_removed=True,all_service_processes_exited=True,
                 remaining_browser_descendants=live,observed_processes=len(processes),native_postmasters=len(ids),
                 native_pids=[q["pid"] for q in ids],tracebacks=stderr.count("Traceback (most recent call last)"),
                 pg_duplicate_stop_diagnostics=stderr.count("RuntimeError: pg_ctl failed:"),stderr_bytes=(out/"stderr.log").stat().st_size))
            if prestop:
                assert code!=0 and "RuntimeError: pg_ctl failed:" in stderr,(code,stderr[-500:])
            elif release=="012":
                assert "RuntimeError: pg_ctl failed:" in stderr,stderr[-300:]
            else:
                assert code==0 and not stderr.strip(),(code,stderr[-300:])
        finally:
            done.set();monitor.join()
            if proc.poll() is None:
                subprocess.run([sys.executable,"-I","-B",str(probe),"--interrupt",str(proc.pid)],capture_output=True,timeout=12)
                proc.wait(timeout=100)
    assert not work.exists()
    save(out/"complete.json",dict(at=datetime.now(timezone.utc).isoformat(),release=release,mode=variant,clean_install_removed=True,
         results={n:ref(out/n) for n in ("installation.json","browser.json","browser-attach.json","before-close.json","after-close.json")}))


if __name__=="__main__":
    run(sys.argv[1],sys.argv[2],sys.argv[3:]==["--prestop"])
