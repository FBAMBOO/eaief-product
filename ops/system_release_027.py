"""Seal explicit direct rate-fact delivery and unresolved source handling over candidate 026."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_025 import CTX, LOCK, ROOT, WS, now, paths, ref, save, write
from system_release_026 import MODULE


def build():
    _, parent = paths('026')
    out, candidate = paths('027')
    assert ref(parent)['sha256'] == 'b8db4eeb9e3507a11604f42bc5e61d55ce78b2249a46ac17db92f8bf93bb0f62'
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
         scope='Explicit source-authorized rate facts and unresolved clarification on the existing ContextService API. A verified comparison without the new mode retains the model selection contract.'))
    print(ref(candidate))


if __name__=='__main__':
    build()
