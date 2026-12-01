"""Smoke-test the current admitted workspace through the protected-session launcher on Windows."""
from argparse import Namespace
from pathlib import Path
import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src")]
from eaief.ui.demo import accepted_views,running
from eaief.ui.__main__ import http
from adapters.agent.reference.session_store import decode


def run(inputs,pg,query,dbt,validator,packages,schemas,out):
    out.mkdir(parents=True,exist_ok=False);rows=[]
    with TemporaryDirectory(prefix="eaief-workspace-launch-") as home:
        session=Path(home)/"session.dpapi"
        args=Namespace(inputs=inputs,pg_bin=pg,port=0,session_file=session,query_python=query,dbt_python=dbt,
                       validator_python=validator,packages=packages,schemas=schemas)
        with running(args) as endpoint:
            binding=decode(session.read_bytes());port=binding["port"];allowed=endpoint["actors"]
            for actor,views in allowed.items():
                token=binding["actors"][actor]
                c,r,_=http(port,token,"/api/views")
                advertised=json.loads(r)
                assert c==200 and sorted(v["id"] for v in advertised["views"])==sorted(views)
                assert actor==advertised["principal"]["actor"]
                for view in views:
                    result=subprocess.run([sys.executable,"-I","-B",str(ROOT/"src/eaief/ui/__main__.py"),"query","--session-file",session,"--actor",actor,"--view",view,"--limit","2"],
                                          check=True,capture_output=True,timeout=90)
                    val=json.loads(result.stdout)
                    assert val["status"]==200 and val["body"]["state"] in ("ready","empty","partial"),(actor,view,val)
                    rows.append(dict(actor=actor,view=view,state=val["body"]["state"],visible=len(val["body"]["items"])))
                assert token.encode() not in session.read_bytes()
                assert http(port,token,"/api/views/U04")[0]==403
            set_requested={row["view"] for row in rows}
        assert not session.exists()
        data=dict(registered=sorted(set_requested),sessions=len(allowed),native_calls=rows,blocked="U04",session_file_removed=True)
    (out/"checks.json").write_text(json.dumps(data,ensure_ascii=False,indent=2),"utf8")
    print("workspace",len(rows),data["registered"])

if __name__=="__main__":run(*(Path(p).resolve() for p in sys.argv[1:]))
