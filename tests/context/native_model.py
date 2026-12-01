"""Verify signed local model assets, measure prompts and exercise a loopback llama.cpp process."""
from contextlib import closing,contextmanager
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import time


class LocalModel:
    def __init__(self,inputs,runtime,weights):
        release=json.loads((inputs/"E3/supply/evidence/native/release-sources.json").read_bytes())["llama"]
        self.pins={r["path"]:r["sha256"] for r in release["exe_files"]}
        for name,expected in self.pins.items():
            if sha256((runtime/name).read_bytes()).hexdigest()!=expected:
                raise ValueError("Unverified native model component "+name)
        weights_pin=sha256(weights.read_bytes()).hexdigest()
        prereg=json.loads((inputs/"E2/context/evidence/prereg.json").read_bytes())["assets"]
        if weights_pin!=prereg["weights"]:
            raise ValueError("Unverified local model weights")
        self.runtime=runtime
        self.weights=weights
        self.weights_sha256=weights_pin
        self.cache={}

    def tokenize(self,text):
        if text not in self.cache:
            cmd=[str(self.runtime/"llama-tokenize.exe"),"-m",str(self.weights),"--stdin","--ids","--no-bos"]
            self.cache[text]=json.loads(subprocess.run(cmd,input=text.encode(),capture_output=True,timeout=35,check=True).stdout)
        return list(self.cache[text])

    @contextmanager
    def server(self):
        with closing(socket.socket()) as probe:
            probe.bind(("127.0.0.1",0))
            port=probe.getsockname()[1]
        key=secrets.token_urlsafe(24)
        cmd=[str(self.runtime/"llama-server.exe"),"-m",str(self.weights),"--host","127.0.0.1","--port",str(port),
             "--api-key",key,"-t","2","-tb","2","-c","1024","-np","1","--no-webui"]
        def post(route,body=None):
            with closing(HTTPConnection("127.0.0.1",port,timeout=50)) as net:
                net.request("POST" if body else "GET",route,body,headers={"Authorization":"Bearer "+key,"Content-Type":"application/json"})
                response=net.getresponse()
                if response.status!=200:
                    raise OSError("Model refused "+route)
                return json.loads(response.read())
        with tempfile.TemporaryDirectory(prefix="eaief-context-model-") as work,tempfile.TemporaryFile() as log:
            proc=subprocess.Popen(cmd,cwd=work,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                for _ in range(300):
                    if proc.poll() is not None:raise RuntimeError("Native model exited before readiness")
                    try:post("/health");break
                    except OSError:time.sleep(.1)
                else:raise TimeoutError("Local model endpoint")
                yield lambda raw:post("/completion",raw)
            finally:
                proc.terminate()
                proc.wait(timeout=15)
