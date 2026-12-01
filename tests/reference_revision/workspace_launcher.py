"""Exercise the actual packaged PowerShell startup, Chromium ticket and session attachment."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from tempfile import gettempdir, mkdtemp
import time
from urllib.parse import urlsplit
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[2]
REV=ROOT/"evidence/reference-revision/20261130"
PKG=REV/"reference-product-010/EAIEF-REF.zip"
OUT=REV/"launcher-portability-010"


def save(path,data):
    path.write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n",encoding="utf8")


def browser(url):
    from playwright.sync_api import sync_playwright
    assert urlsplit(url).hostname=="127.0.0.1"
    dest=Path(os.environ["EAIEF_LAUNCHER_QA_RECEIPT"])
    if dest.is_file():
        dest=dest.with_name(dest.stem+"-attach.json")
    observed=[]
    with sync_playwright() as engine:
        app=engine.chromium.launch(channel="msedge",headless=True,args=["--disable-background-networking","--disable-component-update","--no-first-run"])
        ctx=app.new_context()
        ctx.route("**/*",lambda route: route.continue_() if urlsplit(route.request.url).hostname=="127.0.0.1" else route.abort())
        page=ctx.new_page()
        page.on("response",lambda res: observed.append([urlsplit(res.url).path,res.status]))
        page.goto(url,wait_until="networkidle",timeout=30000)
        view=urlsplit(url).path.rsplit("/",1)[-1]
        assert ["/api/session",200] in observed and ["/api/views",200] in observed and ["/api/views/"+view,200] in observed
        assert not urlsplit(page.url).fragment
        page.screenshot(path=str(dest.with_suffix(".png")))
        save(dest,dict(at=datetime.now(timezone.utc).isoformat(),view=view,browser=app.version,
                       host=urlsplit(page.url).hostname,port=urlsplit(page.url).port,title=page.title(),responses=observed))
        ctx.close()
        app.close()


def interrupt(pid):
    import ctypes
    from ctypes import wintypes
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    kernel.FreeConsole()
    if not kernel.AttachConsole(wintypes.DWORD(pid)):
        raise OSError(ctypes.get_last_error(),"Cannot attach to the dedicated test console")
    assert kernel.SetConsoleCtrlHandler(None,True)
    assert kernel.GenerateConsoleCtrlEvent(0,0)
    time.sleep(.5)
    kernel.FreeConsole()


def wait_for(path,proc,seconds):
    until=time.monotonic()+seconds
    while not path.is_file() and proc.poll() is None and time.monotonic()<until:
        time.sleep(.5)
    return path.is_file()


def run():
    import psutil
    OUT.mkdir(exist_ok=False)
    temp=Path(gettempdir()).resolve()
    work=Path(mkdtemp(prefix="eaief010-ui-")).resolve()
    app=work/"app"
    with ZipFile(PKG) as z:
        for name,pin in json.loads(z.read("inventory.json")).items():
            dst=(app/name).resolve();raw=z.read(name)
            assert dst.is_relative_to(app) and sha256(raw).hexdigest()==pin
            dst.parent.mkdir(parents=True,exist_ok=True);dst.write_bytes(raw)
    packs=[ROOT.parent/name for name in ("EAIEF_product-development-specification_F2-E3_G1-r1_zh.zip","EAIEF_F2_E3_zh.zip")]
    subprocess.run([sys.executable,"-I","-B",str(app/"ops/unpack.py"),*map(str,packs),str(app/".runtime/verified")],capture_output=True,check=True,timeout=90)
    paths=dict(service_python=temp/"e3q11a/service/python.exe",validator_python=Path(sys.executable),
               inputs=app/".runtime/verified",pg_bin=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",
               query_python=temp/"e3q11a/dbt/python.exe",dbt_python=temp/"e3q11c/dbt/python.exe",
               packages=temp/"eaief_e2_reportviewer_packages",schemas=temp/"eaief-e3-rdl-schema-1125")
    config=work/"settings/runtime.json";config.parent.mkdir()
    relative={name:os.path.relpath(path,config.parent) for name,path in paths.items()}
    save(config,relative)
    script=app/"ops/open_workspace.ps1";args=["powershell.exe","-NoProfile","-File",str(script)]
    # BROWSER is Python's standard user-selectable browser command. It starts an actual private Chromium.
    helper='"'+Path(sys.executable).as_posix()+'" -I -B -X utf8 "'+Path(__file__).resolve().as_posix()+'" --browser "%s"'
    env=dict(os.environ,BROWSER=helper,PYTHONIOENCODING="utf-8",PYTHONUTF8="1")
    startup=subprocess.STARTUPINFO();startup.dwFlags |=subprocess.STARTF_USESHOWWINDOW;startup.wShowWindow=0
    bad=work/"settings/incomplete.json";save(bad,{k:v for k,v in relative.items() if k!="schemas"})
    rejected=subprocess.run([*args,"-RuntimeConfig",str(bad),"-SessionFile",str(work/"invalid.session")],env=env,capture_output=True,timeout=25)
    assert rejected.returncode!=0 and b"Runtime configuration must provide exactly" in rejected.stderr and not (work/"invalid.session").exists()
    save(OUT/"configuration.json",dict(package_sha256=sha256(PKG.read_bytes()).hexdigest(),paths_relative=all(not Path(v).is_absolute() for v in relative.values()),
         verified_paths={k:(config.parent/v).resolve()==paths[k].resolve() for k,v in relative.items()},
         bad_missing="schemas",error=rejected.stderr.decode("utf8","replace")[-450:],exit=rejected.returncode,workspace=str(work)))
    for name,opts,actor,view in [("registered",["-RuntimeConfig",str(config)],"task-requester","U01"),
            ("isolated",["-IsolatedDevelopment"],"context-requester","U04")]:
        session=work/(name+".session")
        receipt=OUT/(name+"-browser.json")
        flags=[*args,*opts,"-Actor",actor,"-View",view,"-SessionFile",str(session)]
        log=OUT/(name+"-launcher.log")
        with log.open("wb") as fw:
            proc=subprocess.Popen(flags,cwd=work,env=dict(env,EAIEF_LAUNCHER_QA_RECEIPT=str(receipt)),stdout=fw,stderr=subprocess.STDOUT,
                                  creationflags=subprocess.CREATE_NEW_CONSOLE,startupinfo=startup)
        try:
            assert wait_for(receipt,proc,200), (name,"primary browser",proc.poll())
            first=json.loads(receipt.read_text("utf8"))
            attached=subprocess.run(flags,cwd=work,env=dict(env,EAIEF_LAUNCHER_QA_RECEIPT=str(receipt)),
                                    capture_output=True,timeout=60,startupinfo=startup)
            second=json.loads(receipt.with_name(receipt.stem+"-attach.json").read_text("utf8"))
            assert attached.returncode==0 and first["port"]==second["port"] and first["view"]==second["view"]==view
            released=subprocess.run([sys.executable,"-I","-B",__file__,"--interrupt",str(proc.pid)],cwd=work,capture_output=True,timeout=12)
            assert released.returncode==0
            code=proc.wait(timeout=45)
            with socket.socket() as checked:
                checked.settimeout(2)
                closed=checked.connect_ex(("127.0.0.1",first["port"]))!=0
            assert not session.exists() and closed
            save(OUT/(name+"-result.json"),dict(mode=name,actor=actor,view=view,port=first["port"],start_session="acquired",ps_exit=code,
                 attached=True,revoked_session_file=not session.exists(),listener_closed=closed))
        finally:
            if proc.poll() is None:
                # Stop only our own exact launch tree after preserving any cleanup failure.
                children=psutil.Process(proc.pid).children(recursive=True)
                save(OUT/(name+"-cleanup-failure.json"),dict(pid=proc.pid,children=[p.pid for p in children],session=session.exists()))
                for child in children:
                    try:child.terminate()
                    except psutil.NoSuchProcess:pass
                proc.terminate()
                proc.wait(timeout=15)


if __name__=="__main__":
    if sys.argv[1:2]==["--browser"]:
        browser(sys.argv[2])
    elif sys.argv[1:2]==["--interrupt"]:
        interrupt(int(sys.argv[2]))
    else:
        run()
