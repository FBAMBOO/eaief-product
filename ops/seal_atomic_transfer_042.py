"""Seal independent two-object business material before admitting the 042 transfer study."""
from hashlib import sha256
from itertools import permutations
import json
import os
from pathlib import Path
from secrets import SystemRandom,token_bytes,token_hex
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_policy_seal import now,wire,write
from verify_system_reuse import OUT,checked,read,ref

BASE=OUT.parent/'remediation-042/transfer';PANEL=BASE/'panel'
KEY=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/atomic-transfer-042.dpapi'
AAD=b'EAIEF prospective cross-portfolio two-object business material 042'
CASES=(
    ('aquarium plumbing','pressure certificate','watertight','seeping','flat',False),
    ('clock restoration','movement test','steady','drifting','nested',False),
    ('motion capture calibration','stage check','aligned','offset','columns',True),
    ('ceramic glaze laboratory','firing assessment','stable','crazed','jsonfields',False),
    ('garden irrigation scheduling','flow review','balanced','uneven','flat',True),
    ('kite line manufacture','tension sheet','holding','slipping','narrative',True),
)
ROUTES=('Select card B.','Select card D.','Select card G.')


def entry(shape,label,a,b,value):
    if shape=='flat':return label+': '+json.dumps({'components':[a,b],'reading':value},separators=(',',':'))
    if shape=='nested':return label+' '+json.dumps({'assembly':{'endpoints':[a,b]},'reading':value},separators=(',',':'))
    if shape=='jsonfields':return label+' '+json.dumps({'origin':a,'destination':b,'reading':value},separators=(',',':'))
    if shape=='columns':return '\t'.join((label,a,b,value))
    if shape=='narrative':return f'{label}. From {a} toward {b} the technician recorded {value}.'
    raise ValueError(shape)


def seal():
    p=PANEL/'commitment.json'
    if p.exists():
        prior=read(p);assert prior['program']==ref(Path(__file__).resolve());checked(prior['public']);checked(prior['sealed_gold']);return ref(p)
    rng=SystemRandom();decisions=list(permutations(ROUTES));rng.shuffle(decisions);questions=[];gold=[]
    for domain,actions in zip(CASES,decisions,strict=True):
        industry,term,affirm,opp,fmt,directed=domain;family=token_hex(12);yes,no,ask=actions
        a,b,c=['P'+str(rng.randrange(10000,99999))+'-'+token_hex(2).upper() for _ in range(3)]; assert len({a,b,c})==3
        direction='The order is significant: the first component feeds the second.' if directed else 'The two components may be listed in either order.'
        q=(f'In the {industry} file, find the {term} for components {a} and {b}. {direction} Use only that entry. '
           f"A reading of '{affirm}' calls for '{yes}' A reading of '{opp}' calls for '{no}' "
           f"When this combination lacks a qualifying entry, choose '{ask}' Which card applies?")
        for i,state in enumerate(('positive','negative','wrong_pair','unverified')):
            actual=(affirm,opp,rng.choice((affirm,opp)),rng.choice((affirm,opp)))[i];opposite=opp if actual==affirm else affirm
            consider=(a,b) if directed or rng.randrange(2) else (b,a)
            rows=[entry(fmt,'planning note',a,b,opposite),entry(fmt,'inventory crosscheck',c,b,actual)]
            if i<2:
                rows.extend((entry(fmt,term,*consider,actual),entry(fmt,term,a,c,opposite)))
            elif i==2:
                rows.extend((entry(fmt,term,a,c,actual),entry(fmt,term,b,a,opposite) if directed else entry(fmt,term,c,b,opposite)))
            else:
                rows.append(entry(fmt,'awaiting review',a,b,'not yet measured'))
            rng.shuffle(rows);head='Form columns: record, origin, destination, reading.' if fmt=='columns' else industry.title()+' working file.'
            text='\n'.join((head,*rows));assert len(text)<625
            while len(text)<1080:text+='\n'+f'Consumables ledger {token_hex(2)}: {rng.randrange(11,73)} storage sleeves available.'
            ident='sheet-'+token_hex(8);order=rng.sample(list(ROUTES),3)
            questions.append(dict(id=ident,question=q,record=text,orders=[order[n:]+order[:n] for n in range(3)]))
            gold.append(dict(id=ident,pair=family,domain=industry,condition='decisive' if i<2 else state,state=state,
                             target=(yes,no,ask,ask)[i],no_source_supported=ask,format=fmt,directed=directed))
    rng.shuffle(questions);rng.shuffle(gold);PANEL.mkdir(parents=True,exist_ok=True)
    write(PANEL/'questions.json',wire(questions));clear=wire(dict(salt=token_hex(24),items=gold));nonce,secret=token_bytes(12),token_bytes(32)
    write(PANEL/'oracle.bin',nonce+AESGCM(secret).encrypt(nonce,clear,AAD));KEY.parent.mkdir(parents=True,exist_ok=True)
    write(KEY,win32crypt.CryptProtectData(secret,'EAIEF 042 prospective pair transfer',None,None,None,0))
    subject=ref(OUT.parent/'remediation-040/order-capability/trial-weight-registration.json');desc=read(checked(subject))
    write(p,wire(dict(registered_at=now(),program=ref(Path(__file__).resolve()),public=ref(PANEL/'questions.json'),sealed_gold=ref(PANEL/'oracle.bin'),plaintext_sha256=sha256(clear).hexdigest(),
        candidate=ref(Path(__file__).with_name('atomic_evidence_042.py')),candidate_structure=ref(BASE.parent/'structure.json'),descriptor=subject,anchor_package=desc['candidate'],model_sha256=desc['assets']['weights'],
        release='Only the affirmative eligible_for_fresh_blind boolean in remediation-042/review.json unlocks the native transfer study. Until that decision the answer must remain encrypted.',
        design='Six new industries and four states per family, 3 directed and 3 unordered registered pair roles. Flat arrays, nested arrays, explicit scalar properties, tabular and narrative records; include otherwise matching but reversed endpoints on directional wrong-pair cases. Every expected key occurs once in each option position. The second matched state opposes the first. The two missing-proof states retain distinct endpoints and working notes. Source formatting and route labels are distributed independently of business correctness.',
        criteria='Within each budget, 72 paired keys per arm, score every omission/truncation as incorrect. Compute six-family paired bootstrap 10,000 seed 9246, percentile positions 249 and 9749, lower bound at least -0.05. Also require at least one common option rotation with both genuinely opposite states correct for every family, in both budgets. Both this study and the independently fixed original/known-case requirements must pass for further consideration.')))
    return ref(p)


if __name__=='__main__':print(seal())
