"""Open an authorized isolated workspace on Windows, or attach to an existing local session."""
import argparse
from contextlib import suppress
import json
import os
from pathlib import Path
import runpy
import signal
import subprocess
import sys
from tempfile import gettempdir, TemporaryDirectory
from threading import Event, Thread
from uuid import uuid4
import webbrowser

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"src")]
from adapters.agent.reference.session_store import decode
from eaief.ui.__main__ import http
from eaief.ui.demo import running


def open_view(session_file, actor, view):
    data=decode(session_file.read_bytes())
    actor=actor or data["default"]
    if actor not in data["actors"]:raise ValueError("This principal is not registered for the current demonstration.")
    token=data["actors"][actor]
    status,raw,_=http(data["port"],token,"/api/views")
    if status!=200:raise ValueError("This session has expired. Start the workspace from a new window.")
    permitted=[x["id"] for x in json.loads(raw)["views"]]
    if not permitted or (view and view not in permitted):raise ValueError("This principal is not authorized to open the requested view.")
    view=view or permitted[0]
    status,raw,_=http(data["port"],token,"/api/workspace-ticket",{})
    if status!=200:raise ValueError("The workspace could not issue an access ticket for the current principal.")
    if not webbrowser.open("http://127.0.0.1:"+str(data["port"])+"/workspace/"+view+"#ticket="+json.loads(raw)["ticket"]):
        raise RuntimeError("The system could not open the default browser.")
    print(actor,view,flush=True)


def runtime_paths(settings, validator_python):
    temp = Path(gettempdir())
    paths = dict(inputs=ROOT/".runtime/verified", pg_bin=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",
                 query_python=temp/"e3q11a/dbt/python.exe", dbt_python=temp/"e3q11c/dbt/python.exe",
                 validator_python=validator_python, packages=temp/"eaief_e2_reportviewer_packages",
                 schemas=temp/"eaief-e3-rdl-schema-1125")
    if settings:
        values = json.loads(settings.read_text(encoding="utf-8-sig"))
        expected = set(paths) | {"service_python"}
        if not isinstance(values,dict) or set(values) != expected:
            raise ValueError("Runtime configuration must provide exactly " + ", ".join(sorted(expected)))
        for name, value in values.items():
            if not isinstance(value,str) or not value.strip():
                raise ValueError("Missing runtime path for " + name)
            path = (settings.resolve().parent / value).resolve()
            valid = path.is_file() if name.endswith("_python") else path.is_dir()
            if not valid:
                raise ValueError("Runtime path unavailable for " + name + ": " + str(path))
            if name != "service_python":
                paths[name] = path
    return paths


def supervise():
    """Keep console interrupts outside the PostgreSQL process tree and forward its real exit status."""
    stop=Event()
    previous=signal.signal(signal.SIGINT,lambda *_:stop.set())
    startup=subprocess.STARTUPINFO()
    startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow=subprocess.SW_HIDE

    def forward(source,target):
        while chunk:=source.read1(8192):
            target.buffer.write(chunk)
            target.buffer.flush()

    try:
        import msvcrt
        read_fd,write_fd=os.pipe()
        with os.fdopen(read_fd,"rb",buffering=0) as reader,os.fdopen(write_fd,"wb",buffering=0) as writer:
            handle=msvcrt.get_osfhandle(reader.fileno())
            os.set_handle_inheritable(handle,True)
            startup.lpAttributeList={"handle_list":[handle]}
            command=[sys.executable,"-I","-B","-X","utf8","-u",str(Path(__file__).resolve()),
                     "--workspace-worker",str(handle),*sys.argv[1:]]
            with subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                  creationflags=subprocess.CREATE_NEW_CONSOLE,startupinfo=startup) as worker:
                reader.close()
                readers=[Thread(target=forward,args=(pipe,output)) for pipe,output in
                         ((worker.stdout,sys.stdout),(worker.stderr,sys.stderr))]
                for thread in readers:thread.start()
                try:
                    while worker.poll() is None and not stop.wait(.2):
                        pass
                finally:
                    writer.close()
                    worker.wait()
                    for thread in readers:thread.join()
                return worker.returncode
    finally:
        signal.signal(signal.SIGINT,previous)


def workspace_shutdown(worker):
    stop=Event()
    if worker is not None:
        import msvcrt
        os.set_handle_inheritable(worker,False)
        def watch_parent():
            try:
                with os.fdopen(msvcrt.open_osfhandle(worker,os.O_RDONLY|os.O_BINARY),"rb",buffering=0) as channel:
                    channel.read(1)
            finally:
                stop.set()
        Thread(target=watch_parent,daemon=True).start()
    return stop


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--actor")
    parser.add_argument("--view")
    parser.add_argument("--session-file",type=Path)
    parser.add_argument("--isolated-development",action="store_true",help="Open the nine-view synthetic development workspace")
    parser.add_argument("--validator-python",type=Path,required=True)
    parser.add_argument("--runtime-config",type=Path)
    parser.add_argument("--workspace-worker",type=int,help=argparse.SUPPRESS)
    args=parser.parse_args()
    if args.session_file and args.session_file.exists():
        open_view(args.session_file,args.actor,args.view)
        return
    paths=runtime_paths(args.runtime_config,args.validator_python)
    if os.name=="nt" and args.workspace_worker is None:
        return supervise()
    stop=workspace_shutdown(args.workspace_worker)
    temp=Path(gettempdir())
    session=args.session_file or temp/("eaief-workspace-"+uuid4().hex+".session")
    if args.isolated_development:
        launcher=runpy.run_path(str(ROOT/"integrations/20261130/context-inspector/workspace.py"))
        with TemporaryDirectory(prefix="eaief-isolated-workspace-",ignore_cleanup_errors=True) as home:
            with launcher["running"](Path(home),paths) as (state,_,_,scopes):
                from adapters.agent.reference.session_store import encode
                with session.open("xb") as f:
                    f.write(encode(state))
                try:
                    print("Synthetic development workspace started","127.0.0.1:"+str(state["port"]),"\n Protected local session",session,flush=True)
                    print("Principals and available views",json.dumps(scopes,ensure_ascii=False),flush=True)
                    if not stop.is_set():open_view(session,args.actor,args.view)
                    with suppress(KeyboardInterrupt):stop.wait()
                finally:
                    session.unlink(missing_ok=True)
        return
    config=argparse.Namespace(session_file=session,port=0,**paths)
    with running(config) as live:
        print("Local workspace started",live["host"],"\n Protected local session",session,flush=True)
        print("Principals and available views",json.dumps(live["actors"],ensure_ascii=False),flush=True)
        if not stop.is_set():open_view(session,args.actor,args.view)
        print("Keep this window open while using the workspace. Press Ctrl+C to stop the service and clean up its temporary environment.",flush=True)
        with suppress(KeyboardInterrupt):stop.wait()


if __name__=="__main__":raise SystemExit(main())
