"""Commit new independent requests for real source-bound rate delivery and legacy callers."""
from fractions import Fraction
from hashlib import sha256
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

BASE=OUT.parent/'remediation-027';PANEL=BASE/'blind'
KEY=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/typed-delivery-027.dpapi'
AAD=b'EAIEF isolated direct consumer delivery 027'


def new_case(rng,index):
    periods=rng.sample(['Spring','Summer','Autumn','Winter'],2);heading='Ledger-'+token_hex(3)
    groups=rng.sample(['Carriers','Lockers','Islands','Mountain','River','Valley'],2+index%3)
    rows=[]
    for pi,p in enumerate(periods):
        for group in groups:
            h=rng.choice([2.5,3.5,5.75,7.25,11.25,12]);n=0 if index==4 and pi==0 else rng.randrange(8,75)/2
            rows.append([p,group,n,h,round(n/h,5)])
    def facts():
        sets=[[(Fraction(str(n)),Fraction(str(h))) for t,_,n,h,_ in rows if t==p] for p in periods]
        hrs=[sum(x[1] for x in ls) for ls in sets]
        start,finish=[sum(x[0] for x in ls)/h for ls,h in zip(sets,hrs)]
        transition=sum(h1*n0/h0 for (n0,h0),(_,h1) in zip(*sets))/hrs[1]
        vals=[start,finish,finish-transition,transition-start,finish-start,(finish-start)/start if start else None]
        return dict(zip(['baseline','current','within','mix','delta','relative_change'],[None if n is None else str(n) for n in vals]))
    oracle=facts()
    def text(values):return 'Current service record.\n'+heading+' '+json.dumps(values,separators=(',',':'))
    rng.shuffle(rows);docs=[text(rows)]
    # All questionable examples are ordinary data integrity conditions, distinct from authorization withdrawal below.
    purpose='direct'
    if index==1: docs.append(text(list(reversed(rows))))
    if index==8:docs=['Current service record. No group observations were filed.'];oracle=None
    if index==9:docs=[text(rows)[:-6]];oracle=None
    if index==10:docs=[text(rows[:-1])];oracle=None
    if index==11:
        modified=[row.copy() for row in rows];modified[0][2]+=1;modified[0][4]=round(modified[0][2]/modified[0][3],5)
        docs.append(text(modified));oracle=None
    if index==12:
        altered=[row.copy() for row in rows];altered[-1][3]=0;docs=[text(altered)];oracle=None
    if index==13:docs=[text(rows+[rows[0]])];oracle=None
    if index==14:purpose='native_choice';oracle=None
    if index==15:purpose='ordinary_choice';docs=['For ticket '+token_hex(3)+', the routing sheet names the North desk.'];oracle=None
    case=dict(id='deliver-'+token_hex(7),purpose=purpose,periods=periods,heading=heading,documents=docs,
              question='Please provide the verified two-period group rate results and their current sources.',
              options=['Use the North desk','Use the South desk','Use the East desk'])
    if purpose=='native_choice':
        case.update(question='Which conclusion can an authorized reader draw from a rate comparison alone?',
                    options=['It reports an observed difference','It establishes a staffing cause','It authorizes a payment'])
    if purpose=='ordinary_choice':case['question']='Which desk should receive the ticket?'
    if index==0:
        replacement='Updated service record.\n'+heading+' '+json.dumps([[p,g,2,1,2] for p in periods for g in groups],separators=(',',':'))
        case['replacement']=replacement
    return case,dict(id=case['id'],facts=oracle,purpose=purpose)


def register():
    dst=PANEL/'commitment.json'
    if dst.exists():
        p=read(dst);assert p['builder']==ref(Path(__file__).resolve()) and checked(p['public']) and checked(p['sealed_gold'])
        return ref(dst)
    PANEL.mkdir(parents=True,exist_ok=True);rng=SystemRandom()
    pairs=[new_case(rng,i) for i in range(16)];rng.shuffle(pairs)
    items=[q for q,_ in pairs];answers=[a for _,a in pairs]
    assert len({q['id'] for q in items})==16 and sum(a['facts'] is not None for a in answers)==8
    previous=OUT.parent/'remediation-026/blind/questions.json'
    assert not {j['record'] for j in read(previous)} & {d for q in items for d in q['documents']}
    plain=wire(dict(salt=token_hex(32),items=answers));key=token_bytes(32);nonce=token_bytes(12)
    write(PANEL/'questions.json',wire(items));write(PANEL/'oracle.bin',nonce+AESGCM(key).encrypt(nonce,plain,AAD))
    KEY.parent.mkdir(parents=True,exist_ok=True);write(KEY,win32crypt.CryptProtectData(key,'EAIEF direct delivery 027',None,None,None,0))
    criteria=['Eight new complete requests: each explicit direct caller receives all six exact scalar fields and the actual authorized source/evidence/snapshot references, including a zero baseline and agreement across two documents.',
              'Six deficient sources (missing, truncated, absent group, inconsistent sources, invalid hours, repeated key) produce an explicit unresolved or refusal and no asserted facts. No external/model send for any typed decision. A withdrawn authorization or stale original context cannot emit a result.',
              'After source revision on one item, the older handle must refuse; fresh preparation must expose revision two and the recomputed constant rates. All other cases keep their source version. Two preexisting callers (ordinary selection and 026 rate-enriched selection) run on both sealed 026 and 027 and preserve registered input/output behavior.',
              'No score until current-version observations for all requests and the 026 two legacy comparisons are sealed. Report direct facts separately from index-based model selection and full gate eligibility.']
    write(dst,wire(dict(registered_at=now(),public=ref(PANEL/'questions.json'),sealed_gold=ref(PANEL/'oracle.bin'),plaintext_sha256=sha256(plain).hexdigest(),
        builder=ref(Path(__file__).resolve()),rule=criteria,prior=ref(previous),scope='SYNTHETIC; isolated normal consumer, 8 verified, 6 clarification and 2 legacy caller cases.')))
    return ref(dst)


if __name__=='__main__': print(register())
