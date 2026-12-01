"""Start the unmodified W12-T08 resource workspace with its exact approved provider modules."""
from argparse import ArgumentParser,Namespace
from contextlib import contextmanager
from pathlib import Path
import runpy
from tempfile import gettempdir
from threading import Event

HERE=Path(__file__).resolve().parent

@contextmanager
def running(session,port=0):
    overlay=runpy.run_path(str(HERE/"workspace.py"))
    overlay["check_base"](reviewed=True)
    launch=runpy.run_path(str(overlay["BASE"]/"launch.py"))
    args=Namespace(**overlay["defaults"](),session_file=session,port=port,source_db=None)
    with launch["workspace"](args) as registered:
        yield registered

if __name__=="__main__":
    import json
    p=ArgumentParser(description=__doc__)
    p.add_argument("--session-file",type=Path,default=Path(gettempdir())/"eaief-historical-resource.session")
    p.add_argument("--port",type=int,default=0)
    args=p.parse_args()
    with running(args.session_file,args.port) as views:
        from adapters.agent.reference.session_store import decode
        state=decode(args.session_file.read_bytes())
        print(json.dumps(dict(host="127.0.0.1:"+str(state["port"]),views=sorted(views),session=str(args.session_file)),ensure_ascii=False),flush=True)
        try:Event().wait()
        except KeyboardInterrupt:pass
