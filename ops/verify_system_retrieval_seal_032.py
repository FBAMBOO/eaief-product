"""Register new paired business states and native token boundaries before successor trials."""
from hashlib import sha256
import os
from pathlib import Path
from secrets import SystemRandom,token_bytes,token_hex
import sys
from zipfile import ZipFile

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_retrieval_seal_031 import material
from verify_system_budget_seal_029 import tokenize
from verify_system_policy_seal import now,wire,write
from verify_system_reuse import OUT,checked,read,ref

BASE=OUT.parent/'remediation-032'
PANEL=BASE/'blind'
OLDER=OUT.parent/'remediation-031/blind'
KEY=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/retrieval-interference-032.dpapi'
AAD=b'EAIEF 032 independent borderline retrieval comparison'


def near_record(render,q,record,orders,ident,desired,rng):
    doc=dict(kind='value',known=1,root='snapshot/'+ident,scope=ident,unit='record',valid_from=1,valid_until=40)
    def tokens(s,opts):
        params=[wire(dict(doc,text=s)).decode()]
        return len(tokenize(render(q,params,opts,compact=True)))
    values=[str(rng.randint(10,99)) for _ in range(450)]
    prefix=record+'\nDaily inventory counts at archived depots:\n'
    def format_record(n,pad):
        return prefix+'\n'.join(values[:n])+'\nInspection tags:'+(' red'*pad)+'.'
    lo,hi=0,len(values)
    while lo<hi:
        mid=(lo+hi+1)//2
        if tokens(format_record(mid,0),orders[0])<=desired:lo=mid
        else:hi=mid-1
    for pad in range(12):
        s=format_record(lo,pad);n=tokens(s,orders[0])
        if n==desired:
            counts=[n]+[tokens(s,v) for v in orders[1:]]
            assert all(k==desired for k in counts)
            return s,counts
    raise ValueError('Could not realize frozen native token boundary')


def register():
    target=PANEL/'commitment.json'
    if target.exists():
        p=read(target);assert p['program']==ref(Path(__file__).resolve()) and checked(p['public']) and checked(p['sealed_gold'])
        return ref(target)
    old=OUT.parent/'release-030/candidate/EAIEF-REF.zip'
    with ZipFile(old) as z:
        module={};exec(compile(z.read('src/eaief/context/choices.py'),'<pinned-030-renderer>','exec'),module)
    rng=SystemRandom();questions=[];gold=[]
    domains=('allocation','eligibility','release')
    conditions=('decisive','distractor','insufficient')
    for d,domain in enumerate(domains):
        for j,condition in enumerate(conditions):
            pair=token_hex(8);case='R-'+token_hex(3).upper();order=rng.sample([0,1,2],3)
            values=dict(cap=rng.randint(23,98),hours=rng.randint(10,40))
            for state in (0,1):
                ident='hold-'+token_hex(8);q,record,opts,answer=material(domain,condition,case,state,values)
                q=q.replace("Additional verification.","Scheduling random checks.").replace("Review of the calibre.","Cost records.").replace("The statements are published.","Reviews are issued.")
                orders=[[opts[order[(i+k)%3]] for i in range(3)] for k in range(3)]
                boundary=None
                if state==1:
                    boundary=(1008,1022,1023)[(d+j)%3]
                    record,counts=near_record(module['choice_prompt'],q,record,orders,ident,boundary,rng)
                else:
                    record=record.replace('Historical statistics follow.','Archived intake figures from a different site follow.')
                questions.append(dict(id=ident,question=q,record=record,orders=orders))
                gold.append(dict(id=ident,pair=pair,domain=domain,condition=condition,state=state,
                    target=opts[answer],no_source_supported=opts[answer if condition=='distractor' else 2],
                    free_legacy_compact=boundary))
    rng.shuffle(questions);PANEL.mkdir(parents=True,exist_ok=True)
    allowed=read(OLDER/'commitment.json')
    assert not {q['id'] for q in questions}.intersection(q['id'] for q in read(checked(allowed['public'])))
    write(PANEL/'questions.json',wire(questions))
    plain=wire(dict(salt=token_hex(24),items=gold));secret,nonce=token_bytes(32),token_bytes(12)
    write(PANEL/'oracle.bin',nonce+AESGCM(secret).encrypt(nonce,plain,AAD))
    KEY.parent.mkdir(parents=True,exist_ok=True)
    write(KEY,win32crypt.CryptProtectData(secret,'EAIEF independent blind 032',None,None,None,0))
    write(target,wire(dict(registered_at=now(),public=ref(PANEL/'questions.json'),sealed_gold=ref(PANEL/'oracle.bin'),
        plaintext_sha256=sha256(plain).hexdigest(),program=ref(Path(__file__).resolve()),material_program=ref(Path(__file__).with_name('verify_system_retrieval_seal_031.py')),
        original_protocols=allowed['original_protocols'],previous_panel=ref(OLDER/'commitment.json'),
        comparator=ref(OUT.parent/'release-031/candidate/EAIEF-REF.zip'),legacy=ref(old),
        design='Re-execute the frozen 031 blind panel on 032 and compare to already sealed output for 031. Independently measure both archives in the new 18-case panel, each across three option rotations, fixed 640-character and uncapped source, full and no retrieval. Each archive/panel has 216 keys. Prior release/tokenizer used only to prepare lengths, with zero model completions before registration.',
        gate=allowed['primary'],blind=allowed['blind'].replace('030-full','031-full'),
        boundary='For nine free-budget multiline cases calibrate legacy compact to 1008, 1022 or 1023 native tokens (three cases each) with two tokens reserved under 1024. All legacy-admissible inputs must be sent, every actual receipt must respect 1024, all inputs exceeding every lossless layout require zero sends, and all withdrawals must have zero sends. Report semantic accuracy separately including every refusal as a failure. Distinguish legacy threshold from shortest available digest-preserving representation.',
        custody='Open fresh gold only after all 031 and 032 fresh native rows have been sealed. Old-panel regression has separate registration and must not change fresh scoring or thresholds.')))
    return ref(target)


if __name__=='__main__':print(register())
