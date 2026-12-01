"""Exercise all nine views from tickets issued by the packaged workspace's normal launcher."""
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


def run(output,validator):
    launcher=runpy.run_path(str(ROOT/"ops/open_workspace.py"))
    main=launcher["main"]
    observed={}
    def browse(url):
        u=urlsplit(url)
        view=u.path.rsplit("/",1)[1]
        with closing(HTTPConnection(u.hostname,u.port,timeout=30)) as conn:
            conn.request("GET",u.path)
            res=conn.getresponse()
            assert res.status==200 and b"<html" in res.read().lower()
            conn.request("POST","/api/session",json.dumps({"ticket":parse_qs(u.fragment)["ticket"][0]}),{"Content-Type":"application/json"})
            res=conn.getresponse()
            assert res.status==200
            auth={"Authorization":"Bearer "+json.loads(res.read())["token"]}
            conn.request("GET","/api/views",headers=auth)
            res=conn.getresponse()
            assert res.status==200
            identity=json.loads(res.read())
            assert view in {v["id"] for v in identity["views"]}
            conn.request("GET","/api/views/"+view,headers=auth)
            res=conn.getresponse()
            assert res.status==200
            body=json.loads(res.read())
            observed[view]=dict(actor=identity["principal"]["actor"],state=body["state"],items=len(body["items"]))
        return True
    with TemporaryDirectory(prefix="eaief-view-tickets-") as folder:
        session=Path(folder)/"current.dpapi"
        class Attach:
            def wait(self):
                data=launcher["decode"](session.read_bytes())
                covered=set(observed)
                for actor,token in data["actors"].items():
                    status,raw,_=launcher["http"](data["port"],token,"/api/views")
                    assert status==200
                    for v in json.loads(raw)["views"]:
                        if v["id"] not in covered:
                            launcher["open_view"](session,actor,v["id"])
                            covered.add(v["id"])
        with patch("webbrowser.open",browse),patch.dict(main.__globals__,{"Event":Attach}),patch.object(sys,"argv",[
                "open_workspace.py","--isolated-development","--validator-python",str(validator),"--session-file",str(session)]):
            main()
        assert not session.exists()
    assert set(observed)=={f"U{i:02}" for i in range(1,10)}
    output.mkdir()
    (output/"observations.json").write_text(json.dumps(dict(opened=[{"view":k,**v} for k,v in sorted(observed.items())],
                protected_session_removed=True),ensure_ascii=False,indent=2),encoding="utf8")

if __name__=="__main__":
    run(Path(sys.argv[1]),Path(sys.argv[2]))
