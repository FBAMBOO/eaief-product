"""Bind the actual 044 archive to the prespecified, sealed transfer study before development admission."""
from hashlib import sha256
from pathlib import Path
import sys
from zipfile import ZipFile

SELF=Path(__file__).resolve()
sys.path.insert(0,str(SELF.parent))
from run_claim_format_transfer_044 import AREA,NATIVE,PANEL,design,engine
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def bind():
    trial=design();p=AREA/'archive-binding.json'
    subject=ref(AREA.parent/'typed-claims/subject.json');s=read(checked(subject))
    assert subject['sha256']=='4e29628261700b40ab20525a07007551b2abe4fc8f361304f2117531bdf2efcd'
    assert s['candidate']['sha256']=='bc86e231f70dd052f0cb84576bcd89b9c0c31bd4f05b95ce88503e541d5370cb'
    assert s['protocol']['sha256']=='0a5ecd0ac4a1073d09c060c8e877067e2e6f029a1d9c8ac1650e0570e6340a0f';checked(s['protocol'])
    intake=ref(AREA/'public-input-review.json');pre=read(checked(intake));plan=read(checked(trial));assert intake and pre['protocol']==trial
    assert pre['counts']=={m+'/'+a:72 for m in ('fixed','free') for a in ('D_full','baseline')}
    same_members={}
    with ZipFile(checked(s['candidate'])) as current,ZipFile(checked(pre['anchor_archive'])) as anchor:
        for name in ('src/eaief/context/choices.py','tests/context/native_model.py','tests/context/context_fixture.py'):
            data=current.read(name);assert data==anchor.read(name);same_members[name]=sha256(data).hexdigest()
        for name,h in s['product_members'].items():assert sha256(current.read(name)).hexdigest()==h
    if p.exists():return ref(p)
    assert not (PANEL/'opened.json').exists() and not NATIVE.exists()
    return immutable(p,dict(program=ref(SELF),registered=engine.now(),trial=trial,subject=subject,candidate=s['candidate'],development_protocol=s['protocol'],
        public_budgets=intake,unchanged_render_host_and_fixture=same_members,commitment=plan['commitment'],worker_import=ref(AREA.parent.parent/'remediation-043/claim-lifecycle/transfer-replay-001/receiver-import-binding.json'),
        physical_generations_so_far=0,answers_open=False,native_slot='Wait for strict true development admission, all admitted 042/043 native closure and absence of an active service.'))


if __name__=='__main__':print(bind())
