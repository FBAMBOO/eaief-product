"""Commit four wire formats with opposite current source facts and missing-data controls."""
from hashlib import sha256
import json
import os
from pathlib import Path
from secrets import SystemRandom,token_hex,token_bytes
import sys
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_policy_seal import now,wire,write
from verify_system_reuse import OUT,read,ref,checked

BASE=OUT.parent/'remediation-033/literal-030';PANEL=BASE/'blind'
KEY=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/literal-native-030.dpapi'
AAD=b'EAIEF 030 sealed literal transmission and judgment holdout'


def register():
    dst=PANEL/'commitment.json'
    if dst.exists():
        d=read(dst);assert d['program']==ref(Path(__file__).resolve()) and checked(d['public']) and checked(d['sealed_gold'])
        return ref(dst)
    rand=SystemRandom();questions=[];gold=[]
    for shape in ('literal-backslash-n','actual-newline','nested-json','plain'):
        family=token_hex(8);case='Q-'+token_hex(4).upper();branches=rand.sample(['lemon','navy','copper','lime','silver','rose','ocher','amber'],2)
        ops=['Use the '+b+' service desk.' for b in branches]+['Obtain the current desk assignment.']
        order=rand.sample(ops,3);orders=[order[i:]+order[:i] for i in range(3)]
        q=f'Which service desk does the current assignment for {case} designate? Archive entries belong to other cases. If the current assignment has not been provided, request it.'
        for state in (0,1,2):
            k='literal-'+token_hex(7);branch=(branches[state] if state<2 else None)
            if shape in ('actual-newline','literal-backslash-n'):
                delim='\n' if shape=='actual-newline' else r'\n'
                rec=f'Archived assignment {case}-OLD: occupied.'+delim+('Current assignment '+case+': '+branch+' desk.' if branch else 'Current desk assignment omitted.')
            elif shape=='nested-json':
                item={'context':{'id':case,'current':bool(branch)},'route':({'desk':branch} if branch else {}),'remark':'Scanned entry, annotated "office" on the original.'}
                rec='Reviewed routing export '+json.dumps(item,ensure_ascii=False,separators=(',',':'))+'.'
            else:rec=f'Archived assignment {case}-OLD: occupied. '+('Current assignment '+case+': '+branch+' desk.' if branch else 'Current desk assignment omitted.')
            rec+=' Archived receiving counts follow. '+' '.join('Period '+str(i)+' closed with '+str(rand.randint(5,56))+' local deliveries.' for i in range(24))
            questions.append(dict(id=k,question=q,record=rec,orders=orders))
            gold.append(dict(id=k,pair=family,domain=shape,condition='decisive' if state<2 else 'insufficient',state=state,
                         target=ops[state],no_source_supported=ops[2]))
    rand.shuffle(questions);PANEL.mkdir(parents=True,exist_ok=True);write(PANEL/'questions.json',wire(questions))
    secret,nonce=token_bytes(32),token_bytes(12);plain=wire(dict(salt=token_hex(24),items=gold))
    write(PANEL/'oracle.bin',nonce+AESGCM(secret).encrypt(nonce,plain,AAD));KEY.parent.mkdir(parents=True,exist_ok=True)
    write(KEY,win32crypt.CryptProtectData(secret,'EAIEF literal wire holdout',None,None,None,0))
    protocols={m:ref(OUT.parent/f'evaluation/decision-matrix-{m}-024/protocol.json') for m in ('fixed','free')}
    write(dst,wire(dict(program=ref(Path(__file__).resolve()),registered_at=now(),public=ref(PANEL/'questions.json'),
        plaintext_sha256=sha256(plain).hexdigest(),sealed_gold=ref(PANEL/'oracle.bin'),original_protocols=protocols,
        candidates={'030':ref(OUT.parent/'release-030/candidate/EAIEF-REF.zip'),'literal':ref(BASE/'candidate/EAIEF-REF.zip')},
        model_sha256=read(checked(protocols['fixed']))['model_sha256'],
        design='12 new source cases: literal backslash-n, actual newline, nested JSON quotations, ordinary text. Opposing assignments and missing assignment in each format. Three seed/order rotations 42/43/44, both budgets/arms; 144 keys per sealed archive. Identical 0.5B weight. No inference before holdout commitment. Gold opens after complete raw seal only.',
        fidelity='Compare requested source bytes, model native echo and independent GGUF vocabulary decoding. For literal branch all sent prompts must reproduce the rendered UTF-8 bytes. Every source field, original option and query must agree across arms of matching versions. Count refusals, truncation, actual token budget and zero sends after withdrawal.',
        semantics='Count refusals/truncation as wrong. Report full-minus-baseline, source format, missing-data and paired reversal behavior separately from wire fidelity. Four independently generated format families, paired cluster means, random seed 9246, 10000 replacement draws, sorted endpoints 249/9749, lower bound >= -0.05 in both regimes, and full-versus-previous separately. No blind metric supersedes the unaltered original 24-task two-regime gate.')))
    return ref(dst)


if __name__=='__main__':print(register())
