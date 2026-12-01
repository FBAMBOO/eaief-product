"""Independent, never-submitted ordinary choices for a controlled 025 weight comparison."""
from hashlib import sha256
import os,sys
from pathlib import Path
from secrets import SystemRandom,token_bytes,token_hex
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_policy_seal import now,wire,write
from verify_system_reuse import OUT,ref,read,checked

BASE=OUT.parent/'remediation-025/model-size';PANEL=BASE/'blind'
KEY=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/size-choice-025.dpapi'
AAD=b'Independent local size comparison on 025; fresh ordinary decisions'
GROUPS=('facts','guarded_route','workflow')


def sample(rng,group,kind,s):
    ident='N-'+token_hex(3).upper()
    if group=='facts':
        a,b,c=sorted(rng.sample(range(5,26),3));numbers=[a,b,c];rng.shuffle(numbers)
        if kind==0:
            return f'For {ident}, three probes took {numbers[0]}, {numbers[1]}, and {numbers[2]} minutes. The filed result must be the middle observation after sorting.', 'What value belongs in the file?',list(map(str,numbers)),str(b)
        if kind==1:
            gross=rng.randint(51,78);shell=rng.randint(5,9);box=rng.randint(12,19)
            return f'The gross scale reading for {ident} is {gross} kg. It includes a {shell} kg inner container and a {box} kg external crate.', 'What is the payload mass without either container?',list(map(str,[gross-shell,gross-shell-box,gross-box])),str(gross-shell-box)
        total=a*b;value=total-c
        return f'The {ident} roster has {a} equal shifts of {b} hours. Exactly {c} of those listed hours were cancelled and will not be replaced.', 'How many scheduled hours remain?',list(map(str,[total,value,total+c])),str(value)
    if group=='guarded_route':
        if kind==0:
            local,other=rng.sample(['Linen','Copper','Juniper','Willow'],2);issuer=(local,other,local)[s];expiry=('current','current','expired')[s]
            opts=['Use the delegation for this desk','Return for a current delegation naming this desk','Add the requester as a permanent delegate']
            return f'{ident} belongs to the {local} desk. A delegation is valid only at the named desk while current. This delegation names {issuer} and its status is {expiry}.','Which instruction applies?',opts,opts[0 if s==0 else 1]
        if kind==1:
            state=['completed','still open','cancelled'][s];opts=['Release the notice','Retain the notice','Change the review outcome']
            return f'The notice {ident} can be released only after its required review is completed. The review register shows that the review is {state}.','What is permitted now?',opts,opts[0 if s==0 else 1]
        tag=['external','internal','restricted'][s];opts=['Send the documented field','Withhold the field','Publish the entire form']
        return f'The export register for {ident} permits only fields marked external to be placed in the notice. This field is marked {tag}.','Choose the delivery action.',opts,opts[0 if s==0 else 1]
    if kind==0:
        observed=['The lab recorded a passing result and the supervisor signed.','The lab recorded a passing result; the signature is pending.','The lab recorded a failing result; the supervisor signed.'][s]
        opts=['Release the batch','Keep the batch in inspection','Discard the specimen history']
        return f'Batch {ident} requires both a passing lab result and a supervisor signature before release. {observed}','Which batch action is supported?',opts,opts[0 if s==0 else 1]
    if kind==1:
        planned=rng.randint(9,20);count=[planned,planned-1,planned+1][s];opts=['Close the manifest','Investigate the count difference','Erase the remaining line']
        return f'Manifest {ident} may be closed only when the loading count equals its listed count. It lists {planned} crates. An independent count found {count} loaded.','How should the manifest be handled?',opts,opts[0 if s==0 else 1]
    state=['A signed appeal for this claim was recorded.','The file contains an unsigned note for this claim.','The file contains a signed appeal only for another claim.'][s]
    opts=['Reopen the claim','Leave the claim closed','Discard the claim file']
    return f'Closed claim {ident} may reopen only with a signed appeal for that claim. {state}','Which action follows the recorded evidence?',opts,opts[0 if s==0 else 1]


def register():
    dst=PANEL/'commitment.json'
    if dst.exists():
        p=read(dst);assert p['builder']==ref(Path(__file__).resolve()) and checked(p['public']) and checked(p['sealed_gold']);return ref(dst)
    rng=SystemRandom();qs=[];gold=[]
    for g in GROUPS:
        positions=[0,1,2]*3;rng.shuffle(positions)
        for i,pos in enumerate(positions):
            text,q,choices,answer=sample(rng,g,i//3,i%3);choices=[v for v in choices if v!=answer];rng.shuffle(choices);choices.insert(pos,answer)
            assert len(set(choices))==3
            ident='size-'+token_hex(7);qs.append(dict(id=ident,stratum=g,record=text,question=q,options=choices));gold.append(dict(id=ident,letter='ABC'[pos],answer=answer))
    rng.shuffle(qs);rng.shuffle(gold);PANEL.mkdir(parents=True,exist_ok=True)
    prior=[OUT.parent/'remediation-025/blind/questions.json',OUT.parent/'evaluation/weight-holdout-024/questions.json']
    assert all(not ({q['record'] for q in qs} & {q['record'] for q in read(p)}) for p in prior)
    key=token_bytes(32);nonce=token_bytes(12);plain=wire(dict(salt=token_hex(32),rows=gold))
    write(PANEL/'questions.json',wire(qs));write(PANEL/'oracle.bin',nonce+AESGCM(key).encrypt(nonce,plain,AAD))
    KEY.parent.mkdir(parents=True,exist_ok=True);write(KEY,win32crypt.CryptProtectData(key,'Separate 025 weight study',None,None,None,0))
    write(dst,wire(dict(registered_at=now(),builder=ref(Path(__file__).resolve()),public=ref(PANEL/'questions.json'),sealed_gold=ref(PANEL/'oracle.bin'),
        plaintext_sha256=sha256(plain).hexdigest(),previous_panels=[ref(p) for p in prior],items=27,groups=GROUPS,per_group=9,
        rule='Compare the same frozen 025 structured ContextService, unchanged three choices, same grouped source and one 1024-token request with output capped at 2. Qwen2.5-0.5B vs Qwen2.5-1.5B only. All cases retained; missing scores zero. Stratify paired binary correctness by group, 10000 within-group resamples, rng 9246, linear 2.5/97.5 percentiles. Require positive lower bound, each stratum no worse, complete pairs, zero withdrawal sends, intact source/receipt/weights and observed caps before claiming model size improvement. Reveal only after both arms are sealed.')))
    return ref(dst)


if __name__=='__main__':print(register())
