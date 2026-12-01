"""Pin released open-source binaries and read only upstream's public, disposable CI fixture identity."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import sys
import tarfile
from tempfile import gettempdir
from urllib.request import Request,urlopen

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-042/onelake-protocol"
ASSETS=Path(gettempdir()).resolve()/"eaief-onelake-protocol-042"
RELEASES={"fabric-emulator":("v0.41.1","3db4c6decf8e6552ed6cb53d4ecc364c11fa9f58"),
          "entra-emulator":("v0.9.0","cdbef2c0f3d28c00f19e5f98072406f7382c6d0f")}


def get(url):
    with urlopen(Request(url,headers={"User-Agent":"EAIEF-reference-development"}),timeout=60) as response:
        return response.read()


def supply():
    ASSETS.mkdir(parents=True,exist_ok=True)
    components={}
    for name,(tag,commit) in RELEASES.items():
        api="https://api.github.com/repos/calvinchengx/"+name
        origin="https://raw.githubusercontent.com/calvinchengx/"+name+"/"+commit+"/"
        assert json.loads(get(api+"/commits/"+tag))["sha"]==commit
        release=json.loads(get(api+"/releases/tags/"+tag))
        assets={a["name"]:a for a in release["assets"]}
        archive_name=name+"_"+tag[1:]+"_linux_amd64.tar.gz"
        archive=assets[archive_name]
        checksum=get(assets["checksums.txt"]["browser_download_url"])
        assert "sha256:"+sha256(checksum).hexdigest()==assets["checksums.txt"]["digest"]
        wanted=next(line.split()[0] for line in checksum.decode().splitlines() if line.split()[-1]==archive_name)
        assert archive["digest"]=="sha256:"+wanted
        local=ASSETS/archive_name
        if not local.exists():
            data=get(archive["browser_download_url"])
            assert sha256(data).hexdigest()==wanted
            local.write_bytes(data)
        data=local.read_bytes()
        assert len(data)==archive["size"] and sha256(data).hexdigest()==wanted
        with tarfile.open(fileobj=BytesIO(data),mode="r:gz") as tf:
            member,=[m for m in tf.getmembers() if m.isfile() and Path(m.name).name==name]
            binary=tf.extractfile(member).read()
            assert binary.startswith(b"\x7fELF")
        (ASSETS/name).write_bytes(binary)
        license_text=get(origin+"LICENSE")
        assert b"Apache License" in license_text and b"Version 2.0" in license_text
        out=AREA/(name+"-LICENSE.txt")
        out.parent.mkdir(parents=True,exist_ok=True)
        if not out.exists():out.write_bytes(license_text)
        assert out.read_bytes()==license_text
        components[name]=dict(tag=tag,commit=commit,url=archive["browser_download_url"],archive_sha256=wanted,
            published_length=len(data),binary_sha256=sha256(binary).hexdigest(),license=ref(out),
            checksum_url=assets["checksums.txt"]["browser_download_url"],checksum_sha256=sha256(checksum).hexdigest())
    origin="https://raw.githubusercontent.com/calvinchengx/fabric-emulator/"+RELEASES["fabric-emulator"][1]+"/"
    quick=get(origin+"docs/01-quickstart.md")
    # The local tenant, public sample app registration and documented test secret are used only inside the disposable namespace.
    text=quick.decode()
    test_account=dict(tenant=re.search(r"localhost:8443/([0-9a-f-]{36})/oauth2/v2.0/token",text)[1],
        client=re.search(r"-d client_id=([0-9a-f-]{36})",text)[1],
        fixture=re.search(r"-d client_secret=([^\s\\]+)",text)[1].strip("'\""))
    (ASSETS/"test-registration.json").write_text(json.dumps(test_account),encoding="utf8")
    return immutable(AREA/"supply.json",dict(program=ref(Path(__file__).resolve()),components=components,
        quickstart_url=origin+"docs/01-quickstart.md",quickstart_sha256=sha256(quick).hexdigest(),
        protocol_url=origin+"docs/08-onelake.md",protocol_doc_sha256=sha256(get(origin+"docs/08-onelake.md")).hexdigest(),
        scope="Two upstream Apache-2.0 Linux releases. The Entra emulator's published bootstrap identity is scoped to its fresh local test tenant. No cloud service or business data is used."))


if __name__=="__main__":print(supply())
