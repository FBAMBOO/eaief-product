"""Numbered English retrieval bound to a current source grant and catalog evidence."""
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
from threading import Lock
import time


@contextmanager
def parser(runtime, inputs, model, scale=1000):
    """Start the offline parser in its own interpreter and release its index on close."""
    if type(scale) is not int or scale not in (1000,100000,1000000):
        raise ValueError("Unqualified catalog size")
    command=[str(runtime),"-I","-B","-X","utf8",str(Path(__file__).with_name("worker.py")),
             str(inputs),str(model),str(scale)]
    with subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,encoding="utf8") as process:
        try:
            if not json.loads(process.stdout.readline())["ready"]:
                raise RuntimeError("Numbered parser did not start")
            exchange=Lock()
            def search(principal,query):
                with exchange:
                    process.stdin.write(json.dumps(dict(principal=principal,query=query))+"\n")
                    process.stdin.flush()
                    return json.loads(process.stdout.readline())
            yield search
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


class BoundedRetrieval:
    def __init__(self,catalog,search):
        self.catalog=catalog
        self.search=search
        self.namespace=catalog.ref["tenant"]+"/"+catalog.ref["id"]

    def _grant(self):
        current=int(time.time())
        grant=self.catalog.resolve("retrieval-grant","principal",current,current)
        if grant["status"]!="fact":
            return None
        value=grant["value"]
        if (not isinstance(value,dict) or value.get("namespace")!=self.namespace
                or value.get("profile")!="E3-P05-v8"
                or value.get("principal") not in ("A-public","A-both","B-public","B-both")):
            return None
        return value["principal"],grant["evidence"]["sha256"]

    def lookup(self,namespace,query,as_of,known_at):
        empty={"status":"clarify","rank":[],"items":[]}
        if (namespace!=self.namespace or not isinstance(query,str) or not 0<len(query)<=750
                or type(as_of) is not int or type(known_at) is not int):
            return empty
        try:
            grant=self._grant()
            if not grant:
                return empty
            parsed=self.search(grant[0],query)
            ranks=parsed["rank"]
            if parsed["status"]!="ok" or not ranks or len(ranks)>10 or any(type(i) is not int for i in ranks):
                return empty
            items=[]
            for identifier in ranks:
                fact=self.catalog.resolve("id:"+str(identifier),"descriptor",as_of,known_at)
                if fact["status"]!="fact":
                    return empty
                items.append(dict(id=identifier,version=fact["version"],evidence=fact["evidence"]))
            if grant!=self._grant():
                return empty
            return dict(status="ok",rank=ranks,items=items,namespace=self.namespace)
        except (PermissionError,ValueError,EOFError,BrokenPipeError):
            return empty
