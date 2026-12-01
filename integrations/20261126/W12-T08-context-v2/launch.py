"""Launch this version's loopback workspace or call its normal CLI using a Windows-protected session."""
import argparse
from contextlib import ExitStack, contextmanager
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys
from tempfile import gettempdir, TemporaryDirectory
from threading import Event
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SESSION = Path(gettempdir())/"eaief-workspace-resource-context-v2-20261126.session"


def verify():
    lock=json.loads((HERE/"build.json").read_bytes())
    def check(file,pin):
        if sha256(file.read_bytes()).hexdigest()!=pin:raise ValueError("Changed build component: "+file.name)
    check(HERE/"overlay.zip",lock["archive_sha256"])
    check(Path(__file__).resolve(),lock["launcher_sha256"])
    for path,pin in lock["base_components"].items():check(ROOT/path,pin)
    sys.path[:0]=[str(HERE/"overlay.zip"),str(ROOT),str(ROOT/"src")]
    return lock


@contextmanager
def workspace(args):
    from adapters.agent.reference.demo import demo
    from eaief.ui.demo import accepted_views,assemble
    from overlay import provisions,running
    if args.session_file.exists():raise ValueError("Use a fresh session file or attach using open/query/action")
    with ExitStack() as stack:
        home=Path(stack.enter_context(TemporaryDirectory(prefix="eaief-resource-workspace-",ignore_cleanup_errors=True)))
        registered=accepted_views()
        if not {"U01","U05"}<=registered:raise ValueError("Upstream task and plan views are required")
        tools={k:getattr(args,k).resolve() for k in ("query_python","dbt_python","validator_python","packages","schemas")}
        original=stack.enter_context(demo(args.inputs.resolve(),args.pg_bin.resolve(),home/"host"))
        space,actors,_=assemble(stack,original,args.inputs.resolve(),args.pg_bin.resolve(),home,registered,tools)
        if args.source_db:
            origin=args.source_db.resolve(strict=True)
        else:
            origin=home/"synthetic-sources.sqlite"
            with ZipFile(HERE/"overlay.zip") as z:provisions(origin,z.read("sample.json"))
        state=stack.enter_context(running(stack,original,space,actors,origin,args.port,args.inputs.resolve(),args.pg_bin.resolve(),home))
        from adapters.agent.reference.session_store import encode
        with args.session_file.open("xb") as fp:
            stack.callback(args.session_file.unlink,missing_ok=True)
            fp.write(encode(state))
        yield list(registered)


def main():
    lock=verify()
    if len(sys.argv)>1 and sys.argv[1] in {"open","action","query"}:
        if "--session-file" not in sys.argv and "--port" not in sys.argv:sys.argv.extend(["--session-file",str(SESSION)])
        from eaief.ui.__main__ import main as client
        return client()
    parser=argparse.ArgumentParser(description="EAIEF CAP-04 internal isolation workbench")
    parser.add_argument("command",choices=["serve"])
    temp=Path(gettempdir())
    defaults={"inputs":ROOT/".runtime/verified","pg-bin":temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",
        "query-python":temp/"e3q11a/dbt/python.exe","dbt-python":temp/"e3q11c/dbt/python.exe",
        "validator-python":Path(shutil.which("python") or sys.executable),"packages":temp/"eaief_e2_reportviewer_packages",
        "schemas":temp/"eaief-e3-rdl-schema-1125","session-file":SESSION}
    for key,value in defaults.items():parser.add_argument("--"+key,type=Path,default=value)
    parser.add_argument("--source-db",type=Path,help="Optional local, pre-provisioned, read-only synthetic current_sources authority")
    parser.add_argument("--port",type=int,default=0)
    args=parser.parse_args()
    with workspace(args) as views:
        print(json.dumps({"build":lock["archive_sha256"],"session_file":str(args.session_file),"views":sorted(views)},ensure_ascii=False),flush=True)
        try:Event().wait()
        except KeyboardInterrupt:pass


if __name__=="__main__":main()
