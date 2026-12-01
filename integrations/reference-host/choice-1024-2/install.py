"""Install the opt-in choice host into a previously staged EAIEF 033 reference distribution."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile
from zipfile import ZipFile


def install(archive_path,home):
    with ZipFile(sys.argv[0]) as component:
        manifest=json.loads(component.read("profile.json"))
        payload=component.read("native_model.py")
    if sha256(archive_path.read_bytes()).hexdigest()!=manifest["base"]["sha256"]:
        raise ValueError("The base archive must be the pinned EAIEF 033 distribution")
    if sha256(payload).hexdigest()!=manifest["installed_sha256"]:
        raise ValueError("The component payload does not match the manifest")
    member=manifest["member"]
    with ZipFile(archive_path) as archive:
        inventory=json.loads(archive.read("inventory.json"))
    if inventory.get(member)!=manifest["original_sha256"]:
        raise ValueError("The native host in the archive does not match the selected profile")
    home=home.resolve(strict=True)
    for name,original in inventory.items():
        target=(home/name).resolve(strict=True)
        if not target.is_relative_to(home):
            raise ValueError("Installed archive member is outside the distribution")
        current=sha256(target.read_bytes()).hexdigest()
        if current!=original and not (name==member and current==manifest["installed_sha256"]):
            raise ValueError("Installed distribution differs from 033 at "+name)
    target=home/member
    status="already-installed"
    if target.read_bytes()!=payload:
        with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as tmp:
            staged=Path(tmp.name)
            try:tmp.write(payload)
            except BaseException:
                tmp.close();staged.unlink(missing_ok=True);raise
        try:os.replace(staged,target)
        finally:staged.unlink(missing_ok=True)
        status="installed"
    return dict(status=status,profile=manifest["profile"],base=manifest["base"]["sha256"],
                inventoried_members=len(inventory),member=member,installed_sha256=sha256(target.read_bytes()).hexdigest())


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__,epilog="Select for choice workloads with EAIEF_NATIVE_HOST_PROFILE=choice-1024-2 or LocalModel.server(profile='choice-1024-2'). Leave the environment variable unset for the original profile.")
    parser.add_argument("--archive",type=Path,required=True,help="Original EAIEF-REF.zip for release 033")
    parser.add_argument("--install-root",type=Path,required=True,help="Existing unpacked 033 reference distribution")
    args=parser.parse_args()
    print(json.dumps(install(args.archive,args.install_root),sort_keys=True))
