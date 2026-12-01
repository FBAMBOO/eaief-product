"""Seal bounded compact choices for requests exceeding the normal context limit over candidate 028."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_025 import CTX, LOCK, ROOT, WS, now, paths, ref, save, write
from system_release_025 import CHOICES as MODULE


def build():
    _, parent = paths('028')
    out, candidate = paths('029')
    assert ref(parent)['sha256'] == '0cfca4ff298bc61b41a02fd0db66a968ee4b9757f4c76a7e7e0e3b278e7bcdb5'
    assert ref(ROOT/CTX)['sha256'] == '73743ae36737218c18ebdc0e644c84ef8b242fc49b1634fa1f4d9a546b4118c4'
    assert ref(ROOT/MODULE)['sha256'] == '96bf97f022dec393d3275024d8adb0cd65c998f53d8a39ecaee9c4c32b404240'
    with ZipFile(parent) as archive:
        lock, workspace = archive.read(LOCK), archive.read(WS)
        manifest = json.loads(lock)
        assert manifest['replacements'][CTX]['development_sha256'] == sha256(archive.read(CTX)).hexdigest()
        assert manifest['added'][MODULE] == sha256(archive.read(MODULE)).hexdigest()
    manifest['replacements'][CTX]['development_sha256'] = ref(ROOT/CTX)['sha256']
    manifest['added'][MODULE] = ref(ROOT/MODULE)['sha256']
    updated = (json.dumps(manifest,ensure_ascii=False,indent=2)+'\n').encode()
    old = sha256(lock).hexdigest().encode()
    assert workspace.count(old)==1
    write(LOCK,lock,updated)
    write(WS,workspace,workspace.replace(old,sha256(updated).hexdigest().encode()))
    sys.path.insert(0,str(ROOT/'tests/reference_revision/f4'))
    from build import build as bundle
    bundle(candidate.parent,parent,[CTX,MODULE,LOCK,WS])
    save(out/'impact.json',dict(registered_at=now(),candidate=ref(candidate),parent=ref(parent),
         build=ref(candidate.with_name('build.json')),builder=ref(Path(__file__).resolve()),
         scope='Retry the bounded-choice wire format only on context overflow. Preserve all supplied source and option text, role boundaries and the output reserve.'))
    print(ref(candidate))


if __name__=='__main__':
    build()
