"""Verify the historical resource build's original context manager and two-provider revision set."""
from pathlib import Path
from hashlib import sha256
import json
import runpy
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]

def run(out):
    launch=runpy.run_path(str(ROOT/"integrations/20261130/context-inspector/archived_resource.py"))
    with TemporaryDirectory(prefix="eaief-history-qa-") as home:
        session_file=Path(home)/"protected.session"
        with launch["running"](session_file) as views:
            from adapters.agent.reference.session_store import decode
            from eaief.ui.__main__ import http
            state=decode(session_file.read_bytes())
            assert len(views)==8 and "U04" not in views and state["default"]=="resource-requester"
            actor=state["actors"][state["default"]]
            code,b,_=http(state["port"],actor,"/api/views/U05");assert code==200
            item,=[i for i in json.loads(b)["items"] if i["id"]=="capacity-morning"]
            code,b,_=http(state["port"],actor,"/api/views/U05",dict(operation="impact",record_id=item["id"],revision=item["revision"],parameters={}))
            assert code==200
            summary=json.loads(b)["result"]["summary"]
            assert summary["state"]=="pending_human_decision" and not summary["context_chain"]["staffing_authorized"]
            hashes={name:sha256(Path(sys.modules[name].__file__).read_bytes()).hexdigest() for name in ["eaief.gates.profiles","eaief.knowledge.invalidation"]}
            assert hashes=={"eaief.gates.profiles":"6c0e7311a86e05a63b4d0f51fada2416235d3913a3bb4a8580ccb0a309cd09de",
                            "eaief.knowledge.invalidation":"1abc100378c071669f015cf26949123399c70ef543b913445f1ba4e005782150"}
        assert not session_file.exists()
    out.mkdir(exist_ok=False,parents=True)
    (out/"observations.json").write_text(json.dumps(dict(views=sorted(views),loaded=hashes,default=state["default"],comparison=summary["options"],
            original_resource_build_sha256="0fcd0a6c8edfeba770437dcf6746ac52de6211882e1fb8b76ac16f115d6bc4e5",session_removed=True),ensure_ascii=False,indent=2),"utf8")
    print("Reviewed resource workspace",len(views))

if __name__=="__main__":run(Path(sys.argv[1]))
