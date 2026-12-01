"""Identify the prior blind experiment that is reusable for the unchanged candidate inference path."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable


def verify():
    b=OUT.parent;old=ref(b/'release-034/candidate/EAIEF-REF.zip');new=ref(b/'release-035/candidate/EAIEF-REF.zip')
    impact=ref(b/'release-035/impact.json');i=read(checked(impact));assert i['candidate']==new and i['parent']==old
    blind=ref(b/'remediation-034/review/blind-fresh.json');r=read(checked(blind));assert r['candidates']['034']==old
    provenance=read(checked(r['registration']))
    for key in ('runner','adapter','native_worker'):checked(provenance[key])
    with ZipFile(checked(old)) as before,ZipFile(checked(new)) as after:
        a=json.loads(before.read('inventory.json'));b2=json.loads(after.read('inventory.json'))
        assert all(sha256(before.read(k)).hexdigest()==h for k,h in a.items())
        assert all(sha256(after.read(k)).hexdigest()==h for k,h in b2.items())
        changed=sorted(k for k in set(a)|set(b2) if a.get(k)!=b2.get(k))
        wh='integrations/20261130/context-inspector/'
        assert changed==sorted(wh+k for k in ('workspace.py','development-components.json','reviewed_native_model.py'))
        members=['src/eaief/context/__init__.py','src/eaief/context/choices.py','src/eaief/context/framed_choice.py','tests/context/native_model.py','tests/context/context_fixture.py']
        inference={m:b2[m] for m in members};assert all(a[m]==b2[m] for m in members)
        manifest=json.loads(after.read(wh+'development-components.json'))['replacements']['tests/context/native_model.py']
        assert manifest['development_sha256']==b2['tests/context/native_model.py'] and manifest['reviewed_sha256']==b2[wh+'reviewed_native_model.py']
    return immutable(OUT.parent/'remediation-035/review/blind-reuse-034.json',dict(program=ref(Path(__file__).resolve()),
        new_candidate=new,originating_candidate=old,impact=impact,originating_blind_review=blind,originating_native_seal=r['sealed'],
        originating_registration=r['registration'],unchanged_native_path=inference,changed_archive_members=changed,weights=r['model_sha256'],
        scope='Reused 034 experiment for the same isolated choice engine, registered literal tokenizer and selected reference host. All 034 observations keep their original version and execution times. No 035 native blind measurement is asserted; the cold reviewed startup route has separate installation evidence.'))


if __name__=='__main__':print(verify())
