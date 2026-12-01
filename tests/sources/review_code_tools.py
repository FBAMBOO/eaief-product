"""Check typed source revisions and native digests through each public delegated read port."""
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import sqlite3
import subprocess
import sys


def run(root,card,inputs,pg,out):
    sys.path[:0]=[str(root),str(root/"tests/sources")]
    from adapters.source.scoped import Unavailable
    from scoped_fixture import scoped_fixture
    from code_tools import git_data,tools_data
    from tool_observer import observe
    out.mkdir(parents=True,exist_ok=False)
    entries,rules,_=(git_data if card=="S09" else tools_data)(out)
    key=next(iter(entries))
    field="objects" if card=="S09" else "tools"
    checks=[]
    def check(name,actual,expected):checks.append(dict(case=name,actual=actual,expected=expected,passed=actual==expected))
    with scoped_fixture(inputs,pg,out,card,policy=rules) as (catalog,ledger,grant,_,_):
        port=import_module("adapters.source.class_"+str(int(card[1:]))).open_source(catalog,out)
        for k,event in entries.items():ledger.event("site_east",k,1,event,acl=["analyst"])
        def get():
            try:return port.call("read",key)
            except (Unavailable,PermissionError):return None
        if card=="S09":
            commit=rules[field][key]["commit"]
            native=subprocess.run(["git","-C",str(out/"repo"),"cat-file","blob",commit+":artifact.txt"],capture_output=True,check=True).stdout
            check("original git bytes",get()["quotation"],native.splitlines()[0].decode())
        else:
            check("absence of native observation",get()["effect"],"unknown")
            observe(out/"receiver.sqlite","API")
            check("authorized native observation",get()["effect"],"verified")
        for epoch,version in enumerate((True,1.0),2):
            bad=deepcopy(rules)
            bad[field][key]["revision"]=version
            grant(epoch,policy=bad)
            check("typed revision "+repr(version),get() is None,True)
        grant(4,policy=rules)
        check("restored integer revision",get() is not None,True)
        if card=="S09":
            malformed=deepcopy(rules)
            malformed[field][key]["first"]=True
            grant(5,policy=malformed)
            check("typed lower range of quoted native lines",get() is None,True)
        else:
            with closing(sqlite3.connect(out/"receiver.sqlite")) as receiver,receiver:
                receiver.execute("INSERT INTO observations SELECT * FROM observations WHERE transport='API'")
            check("two indistinguishable receipts unresolved",get()["effect"],"unknown")
        port.call("close")
    module=root/"adapters/source"/("class_"+str(int(card[1:])))/"__init__.py"
    (out/"checks.json").write_text(json.dumps(dict(source_sha256=sha256(module.read_bytes()).hexdigest(),checks=checks),indent=2)+"\n",encoding="utf8")
    print(card,len(checks),[r['case'] for r in checks if not r['passed']])


if __name__=="__main__":
    run(Path(sys.argv[1]).resolve(),sys.argv[2],*(Path(p).resolve() for p in sys.argv[3:]))
