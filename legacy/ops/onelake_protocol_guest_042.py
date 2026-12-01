"""Exercise the upstream DFS protocol against a private restartable emulator and read back real Delta files."""
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import signal
import subprocess
from time import monotonic,sleep
from urllib.parse import urlencode,urlsplit
from zipfile import ZipFile, ZIP_DEFLATED


def request(port, method, path, *, body=b"", headers=None, accepted=(200,)):
    with closing(HTTPConnection("127.0.0.1",port,timeout=10)) as conn:
        conn.request(method,path,body=body,headers=headers or {})
        resp=conn.getresponse();data=resp.read();meta=dict(resp.getheaders())
    if resp.status not in accepted:
        raise RuntimeError(f"{method} {path.split('?')[0]} returned {resp.status}")
    return resp.status,data,meta


def wait_for(port,path):
    end=monotonic()+28
    while monotonic()<end:
        try:
            request(port,"GET",path)
            return
        except (OSError,RuntimeError):
            sleep(.15)
    raise RuntimeError(f"Local service {port} did not become ready")


def stop(proc):
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=12)


def run():
    os.setgroups([]);os.setgid(61342);os.setuid(61342);os.chdir("/work")
    principal=json.loads(Path("/input/test-registration.json").read_bytes())
    issuer="http://127.0.0.1:8443/"+principal["tenant"]+"/v2.0"
    env=dict(os.environ,PORT="8443",TLS_ENABLED="false",ORIGIN_MODE="compat",PUBLIC_ORIGIN="http://127.0.0.1:8443",
             ENTRA_DATA_DIR="/work/tenant",GOMEMLIMIT="112MiB",GOMAXPROCS="1")
    entra=subprocess.Popen(["/tool/entra-emulator"],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def fabric():
        return subprocess.Popen(["/tool/fabric-emulator","-addr","127.0.0.1:9443","-disable-tls","-data-dir","/work/fabric",
            "-entra-issuer",issuer,"-entra-jwks-url","http://127.0.0.1:8443/"+principal["tenant"]+"/discovery/v2.0/keys",
            "-tenant-admins",principal["client"]],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def token(audience):
        form=urlencode(dict(client_id=principal["client"],client_secret=principal["fixture"],grant_type="client_credentials",
                            scope=audience+"/.default")).encode()
        _,raw,_=request(8443,"POST","/"+principal["tenant"]+"/oauth2/v2.0/token",body=form,
                        headers={"Content-Type":"application/x-www-form-urlencoded"})
        return json.loads(raw)["access_token"]
    def post(path,content,auth):
        _,raw,headers=request(9443,"POST",path,body=json.dumps(content).encode(),
            headers={"Content-Type":"application/json","Authorization":"Bearer "+auth},accepted=(200,201,202))
        item=json.loads(raw) if raw.strip() else {}
        if not item.get("id"):
            target=next((v for k,v in headers.items() if k.lower()=="location"),None)
            if target:
                _,response,_=request(9443,"GET",urlsplit(target).path,headers={"Authorization":"Bearer "+auth})
                item=json.loads(response)
        return item["id"]
    p=None
    try:
        discovery="/"+principal["tenant"]+"/v2.0/.well-known/openid-configuration"
        wait_for(8443,discovery)
        control=token("https://api.fabric.microsoft.com")
        data_token=token("https://storage.azure.com")
        p=fabric();wait_for(9443,"/health")
        workspace=post("/v1/workspaces",{"displayName":"EAIEF Local Reference"},control)
        item=post("/v1/workspaces/"+workspace+"/items",{"displayName":"EAIEF_Reference","type":"Lakehouse"},control)
        prefix="/"+workspace+"/"+item+"/Tables/"
        def headers(t):
            return {"Host":"onelake.dfs.fabric.microsoft.com","Authorization":"Bearer "+t}
        changes=[]
        with ZipFile("/input/tables.zip") as source:
            contents=source.namelist()
            folders=sorted({str(d) for name in contents for d in Path(name).parents if str(d)!="."},key=lambda f:(f.count("/"),f))
            for name in folders:
                request(9443,"PUT",prefix+name+"?resource=directory",headers=headers(data_token),accepted=(200,201))
            for name in sorted(contents,key=lambda n:("_delta_log/" in n,n)):
                blob=source.read(name);url=prefix+name;before=monotonic()
                statuses=[]
                for method,query,body,ok in [("PUT","?resource=file",b"",(200,201)),("PATCH","?action=append&position=0",blob,(200,202)),
                                              ("PATCH","?action=flush&position="+str(len(blob)),b"",(200,201))]:
                    code,_,_=request(9443,method,url+query,body=body,headers=headers(data_token),accepted=ok)
                    statuses.append(code)
                changes.append(dict(name=name,length=len(blob),sha256=sha256(blob).hexdigest(),statuses=statuses,
                                    elapsed_ms=(monotonic()-before)*1000))
        first=p.pid;stop(p);p=fabric();wait_for(9443,"/health")
        fresh=token("https://storage.azure.com")
        with ZipFile("/output/readback.zip","x",compression=ZIP_DEFLATED) as receivers:
            for row in changes:
                found,actual,_=request(9443,"GET",prefix+row["name"],headers=headers(fresh))
                row.update(read_status=found,read_sha256=sha256(actual).hexdigest(),read_bytes=len(actual))
                receivers.writestr(row["name"],actual)
        result=dict(workspace=workspace,lakehouse=item,boot_pids=[first,p.pid],uid=os.getuid(),route_table=Path("/proc/net/route").read_text(),
                    authorized_receivers=["local Fabric control plane","local OneLake DFS","local Entra token service"],files=changes)
        Path("/output/native.json").write_text(json.dumps(result,sort_keys=True),encoding="utf8")
    finally:
        if p is not None:stop(p)
        stop(entra)


if __name__=="__main__":run()
