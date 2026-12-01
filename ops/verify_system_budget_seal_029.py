"""Commit independent consumer records at exact native token boundaries without generating model responses."""
from hashlib import sha256
import json,os,subprocess,sys
from pathlib import Path
from secrets import SystemRandom,token_bytes,token_hex
from zipfile import ZipFile
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_blind_run_025 import TEMP,MODEL
from verify_system_policy_seal import now,wire,write
from verify_system_reuse import OUT,read,ref,checked

BASE=OUT.parent/'remediation-029';PANEL=BASE/'blind'
KEY=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/compact-window-029.dpapi'
AAD=b'EAIEF 029 exact native token boundary holdout'
COMPACT='Check evidence, authority and prerequisites. Letter only.'
TOKENIZER=TEMP/'e3q11-llama/llama-tokenize.exe'


def tokenize(prompt):
    return json.loads(subprocess.run([str(TOKENIZER),'-m',str(MODEL),'--stdin','--ids','--no-bos'],
       input=prompt.encode(),capture_output=True,check=True).stdout)


def compact(full):return '<|im_start|>system\n'+COMPACT+full[full.index('<|im_end|>'):]


def register():
    dst=PANEL/'commitment.json'
    if dst.exists():
        p=read(dst);assert p['program']==ref(Path(__file__).resolve()) and checked(p['public']) and checked(p['sealed_gold']);return ref(dst)
    rng=SystemRandom();old=OUT.parent/'release-028/candidate/EAIEF-REF.zip'
    with ZipFile(old) as z:
        module={};exec(compile(z.read('src/eaief/context/choices.py'),'<pinned-028-renderer>','exec'),module)
    render=module['choice_prompt'];items=[];gold=[]
    names=['Copper','Juniper','Silver','North','Lemon','Clay'];colors=['red','green','blue','white','black','yellow','brown','pink']
    positions=[0,1,2]*4;rng.shuffle(positions)
    for idx,desired in enumerate([880,980,1021,1022,1023,1033,1053,'compact_edge','over_edge',1084,1160,1280]):
        ident='window-'+token_hex(6);roles=rng.sample(names,3);p=positions.pop();answer=roles[p]
        case='N-'+token_hex(3);q='Which desk does the final approved assignment name for ticket '+case+'?'
        opts=[v+' desk' for v in roles]
        doc=dict(kind='value',unit='record',scope=ident,root='snapshot/'+ident,valid_from=1,valid_until=40,known=1)
        phases=rng.sample(range(110,890),68);auditlines=[f'Log {i+1} confirmed tray {n} at cycle {i%8+1}; status recorded.' for i,n in enumerate(phases)]
        colors_for=[rng.choice(colors) for _ in range(64)]
        def generate(n,pad):
            text=('Dispatch packet '+case+'. Supporting entries are ordered by checkpoint.\n'+'\n'.join(auditlines[:n])+
                  '\nRoutine tray labels: '+' '.join(colors_for[:pad])+'.\nFinal approved assignment: '+answer+' desk.')
            full=render(q,[wire(dict(doc,text=text)).decode()],opts)
            return text,full
        _,prototype=generate(0,0);difference=len(tokenize(prototype))-len(tokenize(compact(prototype)))
        target=(1022+difference if desired=='compact_edge' else 1023+difference if desired=='over_edge' else desired)
        lo,hi=0,len(auditlines)
        while lo<hi:
            mid=(lo+hi+1)//2
            if len(tokenize(generate(mid,0)[1]))<=target:lo=mid
            else:hi=mid-1
        base_n=lo
        for pad in range(len(colors_for)+1):
            text,full=generate(base_n,pad);length=len(tokenize(full))
            if length==target:break
            if length>target:raise ValueError('Native token target skipped')
        else:raise ValueError('Insufficient independent labels for length target')
        short=len(tokenize(compact(full)));assert length-short==difference
        target_layout='full' if length<=1022 else 'compact' if short<=1022 else 'reject'
        items.append(dict(id=ident,record=text,question=q,options=opts))
        gold.append(dict(id=ident,full_tokens=length,compact_tokens=short,layout=target_layout,answer=opts[p],letter='ABC'[p]))
    assert {g['layout'] for g in gold}=={'full','compact','reject'} and any(g['compact_tokens']==1022 for g in gold) and any(g['compact_tokens']==1023 for g in gold)
    rng.shuffle(items);rng.shuffle(gold);PANEL.mkdir(parents=True,exist_ok=True)
    key=token_bytes(32);nonce=token_bytes(12);plain=wire(dict(salt=token_hex(32),rows=gold))
    write(PANEL/'questions.json',wire(items));write(PANEL/'oracle.bin',nonce+AESGCM(key).encrypt(nonce,plain,AAD))
    KEY.parent.mkdir(parents=True,exist_ok=True);write(KEY,win32crypt.CryptProtectData(key,'EAIEF 029 exact budgets',None,None,None,0))
    write(dst,wire(dict(registered_at=now(),public=ref(PANEL/'questions.json'),sealed_gold=ref(PANEL/'oracle.bin'),plaintext_sha256=sha256(plain).hexdigest(),
        program=ref(Path(__file__).resolve()),previous=ref(old),source='Fresh approved synthetic records; native tokenizer only during construction. No model responses before commitment.',
        rule='028 full-layout comparator and 029 normal entry get identical full source, options and order. Require identical re-tokenized full/compact source suffix, actual native reserved output of two, old full whenever full fits, one compact send only where it fits, and zero real sends when neither fits or after withdrawal. Test on/over both boundaries. Track native choices descriptively; source and budget handling are the endpoint under test. Unseal only after complete raw receiver observations in both arms.')))
    return ref(dst)


if __name__=='__main__':print(register())
