"""Seal support for independently sourced grouped tables under an existing trusted comparison grant."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_025 import CTX, LOCK, ROOT, WS, now, paths, ref, save, write
from system_release_026 import MODULE


def build():
    _,parent=paths('027')
    out,candidate=paths('028')
    assert ref(parent)['sha256']=='9b39d3d5a7b47561a63d7bdc19a1ec829465714d9206e082f66bca848a04429b'
    package='src/eaief/context/_package.py'
    reviewed='src/eaief/context/reviewed_package.py'
    with ZipFile(parent) as z:
        lock,workspace,old=z.read(LOCK),z.read(WS),z.read(package)
        manifest=json.loads(lock)
        assert manifest['replacements'][CTX]['development_sha256']==sha256(z.read(CTX)).hexdigest()
        assert manifest['added'][MODULE]==sha256(z.read(MODULE)).hexdigest() and reviewed not in z.namelist()
    old_pin=sha256(old).hexdigest()
    frozen=json.loads((ROOT/'integrations/20261126/W12-T08-context-v2/build.json').read_bytes())['base_components']
    assert frozen[package]==old_pin
    replacement=dict(module='eaief.context._package',reviewed_file='../../../'+reviewed,
                     reviewed_sha256=old_pin,development_sha256=ref(ROOT/package)['sha256'])
    manifest['replacements']={package:replacement,**manifest['replacements']}
    manifest['replacements'][CTX]['development_sha256']=ref(ROOT/CTX)['sha256']
    manifest['added'][MODULE]=ref(ROOT/MODULE)['sha256']
    new=(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n').encode()
    previous=sha256(lock).hexdigest().encode()
    assert workspace.count(previous)==1
    write(reviewed,b'',old)
    write(LOCK,lock,new)
    write(WS,workspace,workspace.replace(previous,sha256(new).hexdigest().encode()))
    sys.path.insert(0,str(ROOT/'tests/reference_revision/f4'))
    from build import build as bundle
    bundle(candidate.parent,parent,[CTX,MODULE,package,reviewed,LOCK,WS])
    save(out/'impact.json',dict(registered_at=now(),candidate=ref(candidate),parent=ref(parent),
         build=ref(candidate.with_name('build.json')),builder=ref(Path(__file__).resolve()),
         scope='A source-registered grouped comparison can use multiple independently authenticated hard value atoms. Every participating value source must contain its registered table and observations must agree; ordinary hard atom cardinality is unchanged.'))
    print(ref(candidate))


if __name__=='__main__':
    build()
