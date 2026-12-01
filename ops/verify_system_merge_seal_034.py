"""Register previously unseen 034 source formats and exact literal token boundaries."""
from hashlib import sha256
import json
import os
from pathlib import Path
from secrets import SystemRandom,token_hex,token_bytes
import sys
from zipfile import ZipFile
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_literal_gate_030 import literal_ids
from verify_system_policy_seal import now,wire,write
from verify_system_reuse import OUT,checked,read,ref

BASE=OUT.parent/'remediation-034';PANEL=BASE/'blind'
KEY=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/merge-wire-034.dpapi'
AAD=b'EAIEF independent literal profile merge holdout 034'


def size_record(render,scope,q,opts,initial,target,rng):
    attrs=dict(kind='value',known=1,root='snapshot/'+scope,scope=scope,unit='record',valid_from=1,valid_until=40)
    rows=[f'Archive cycle {i}: queue {rng.randint(10,89)}, lots {rng.randint(11,70)}.' for i in range(130)]
    def build(n,extra):
        return initial+'\nClosed archive counts:\n'+'\n'.join(rows[:n])+'\nArchived label:'+(' red'*extra)+'.'
    def count(record,order):
        return len(literal_ids(render(q,[wire(dict(attrs,text=record)).decode()],order)))
    low,high=0,len(rows)
    while low<high:
        mid=(low+high+1)//2
        if count(build(mid,0),opts[0])<=target:low=mid
        else:high=mid-1
    for extra in range(32):
        text=build(low,extra)
        if count(text,opts[0])==target:
            assert all(count(text,opt)==target for opt in opts[1:])
            return text
    raise ValueError('Could not prepare the registered literal token count')


def register():
    dst=PANEL/'commitment.json'
    if dst.exists():
        d=read(dst);assert d['program']==ref(Path(__file__).resolve()) and checked(d['public']) and checked(d['sealed_gold'])
        return ref(dst)
    rand=SystemRandom();questions=[];gold=[];archive=OUT.parent/'release-033/candidate/EAIEF-REF.zip'
    with ZipFile(archive) as z:
        spec={};exec(compile(z.read('src/eaief/context/choices.py'),'<sealed-033-renderer>','exec'),spec)
    for z,shape in enumerate(('literal-quote','multiline','nested-json','unicode-frame')):
        family=token_hex(8);case='batch-'+token_hex(5);bins=rand.sample(['north','west','east','south','central','upper'],2)
        options=['File in the '+b+' cabinet.' for b in bins]+['Obtain the signed cabinet entry.']
        order=rand.sample(options,3);orders=[order[i:]+order[:i] for i in range(3)]
        q=f'Which cabinet does the signed filing entry for {case} name? Ignore superseded submissions; request the signed entry if missing.'
        for state in range(3):
            ident='join-'+token_hex(7);value=bins[state] if state<2 else None
            text='Signed cabinet for '+case+' = '+value+'.' if value else 'No signed cabinet entry is available.'
            if shape=='literal-quote':record=f'Archive path CAB\\north\\note.literal; original annotation "The bill".\n'+text
            elif shape=='multiline':record='Earlier filing record: canceled.\r\nVerified import follows.\n'+text
            elif shape=='nested-json':record='Entry export\n'+json.dumps({'signature':{'case':case,'cabinet':value},'history':'Voided line "west"; display tag \\n.'},ensure_ascii=False)
            else:record='Review Signer / boîte / 🗂 duplicate labels: F12, |, [4], <card>.\n'+text
            target=(550,1022,2000)[(z+state)%3]
            record=size_record(spec['choice_prompt'],ident,q,orders,record,target,rand)
            assert len(record)>640
            questions.append(dict(id=ident,question=q,record=record,orders=orders))
            gold.append(dict(id=ident,pair=family,domain=shape,condition='decisive' if value else 'insufficient',state=state,
                    target=options[state],no_source_supported=options[2],free_first_layout_literal_tokens=target))
    rand.shuffle(questions);PANEL.mkdir(parents=True,exist_ok=True);write(PANEL/'questions.json',wire(questions))
    plain=wire(dict(salt=token_hex(24),items=gold));key,nonce=token_bytes(32),token_bytes(12)
    write(PANEL/'oracle.bin',nonce+AESGCM(key).encrypt(nonce,plain,AAD));KEY.parent.mkdir(parents=True,exist_ok=True)
    write(KEY,win32crypt.CryptProtectData(key,'EAIEF 034 independent merge wire holdout',None,None,None,0))
    protocols={m:ref(OUT.parent/f'evaluation/decision-matrix-{m}-024/protocol.json') for m in ('fixed','free')}
    write(dst,wire(dict(registered_at=now(),program=ref(Path(__file__).resolve()),public=ref(PANEL/'questions.json'),sealed_gold=ref(PANEL/'oracle.bin'),
        plaintext_sha256=sha256(plain).hexdigest(),model_sha256=read(checked(protocols['fixed']))['model_sha256'],original_protocols=protocols,semantic_parent=ref(archive),
        prior_budget=ref(OUT.parent/'remediation-033/budget/end.json'),prior_full_slot=ref(OUT.parent/'remediation-033/native-context-slot/attempt-002/registration.json'),
        design='12 new signed-file assignments spanning four independent source-format families with two opposite facts and one missing fact. Three option rotations/seeds × two budgets × full/no retrieval = 144 keys per build. Compare 033 and the separately frozen integration candidate. Normal 033 first layout calibrated prospectively by literal tokenizer to 550, exactly 1022 or 2000 tokens, four cases each. Free and fixed inputs retain all eligible source attributes and options. No model completions or access to gold before registration.',
        criteria='Primary: execute same frozen 288 original real decisions, paired 24-task bootstrap at seed 9246/10000 samples and sorted bounds 249/9749. Both budget lower limits must reach -0.05 for advancement; refusals and truncation score zero. Fresh blind: same margin on four format-family clusters, report accuracy, counterfactuals and missing information. Byte and source fidelity separately require actual candidate model echo and independent GGUF decode to match requested UTF-8, one untruncated receipt for admissible cases, zero receipts on true over-budget/withdrawal, preserve whole source across lossless fallback. Evaluate the 21 established budget keys and all 18 historical 1022-token truncated keys. Do not replace original business criterion with new panel or functional success.',
        custody='032/033 published assessments kept separate. New oracle stays encrypted until raw observations for the comparison are sealed. Break-glass or rerouting the gold is not part of this study.')))
    return ref(dst)


if __name__=='__main__':print(register())
