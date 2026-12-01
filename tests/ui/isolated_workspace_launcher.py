"""Exercise the actual Windows launcher entry point, protected session attachment and ticket redemption."""
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit

ROOT=Path(__file__).resolve().parents[2]


def check(destination,validator):
    launcher=runpy.run_path(str(ROOT/"ops/open_workspace.py"))
    open_workspace=launcher["main"]
    observed=[]
    def consume(url):
        link=urlsplit(url)
        with closing(HTTPConnection(link.hostname,link.port,timeout=60)) as connection:
            connection.request("GET",link.path)
            res=connection.getresponse();assert res.status==200 and b"<html" in res.read().lower()
            connection.request("POST","/api/session",json.dumps({"ticket":parse_qs(link.fragment)["ticket"][0]}),{"Content-Type":"application/json"})
            res=connection.getresponse();assert res.status==200
            auth="Bearer "+json.loads(res.read())["token"]
            connection.request("GET","/api/views",headers={"Authorization":auth})
            res=connection.getresponse();assert res.status==200
            actor=json.loads(res.read())["principal"]["actor"]
            view=link.path.split("/")[-1]
            connection.request("GET","/api/views/"+view,headers={"Authorization":auth})
            res=connection.getresponse();assert res.status==200
            data=json.loads(res.read());observed.append(dict(actor=actor,view=view,items=len(data["items"]),state=data["state"]))
        return True
    with TemporaryDirectory(prefix="eaief-launch-qa-") as directory:
        session=Path(directory)/"test.session"
        class Waiting:
            def wait(self):
                assert session.is_file()
                with patch.object(sys,"argv",["open_workspace.py","--session-file",str(session),"--validator-python",str(validator),"--actor","resource-requester","--view","U05"]):
                    open_workspace()
        with patch("webbrowser.open",consume),patch.dict(open_workspace.__globals__,{"Event":Waiting}),patch.object(sys,"argv",
                ["open_workspace.py","--isolated-development","--validator-python",str(validator),"--session-file",str(session)]):
            open_workspace()
        assert not session.exists()
    assert [(r["actor"],r["view"]) for r in observed]==[("context-requester","U04"),("resource-requester","U05")]
    destination.mkdir(parents=True,exist_ok=False)
    (destination/"observations.json").write_text(json.dumps(dict(opened=observed,protected_session_removed=True),indent=2),"utf8")


if __name__=="__main__":check(Path(sys.argv[1]),Path(sys.argv[2]))
