"""Commit independent multiple-source, revision and ordinary caller cases before 028 observation."""
from hashlib import sha256
import json,os,sys
from pathlib import Path
from secrets import SystemRandom,token_bytes,token_hex
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_delivery_seal_027 import new_case
from verify_system_policy_seal import now,wire,write
from verify_system_reuse import OUT,read,ref,checked

BASE=OUT.parent/'remediation-028';PANEL=BASE/'blind'
KEY=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/typed-sources-028.dpapi'
AAD=b'EAIEF fresh multisource receipt 028'


def register():
    dst=PANEL/'commitment.json'
    if dst.exists():
        p=read(dst);assert p['program']==ref(Path(__file__).resolve()) and checked(p['public']) and checked(p['sealed_gold'])
        return ref(dst)
    rng=SystemRandom();items=[];gold=[]
    for i in range(14):
        case,g=new_case(rng,i%8);case.pop('replacement',None);case['id']='multi-'+token_hex(8)
        text=case['documents'][0];head=case['heading']+' ';rows=json.loads(text.split(head)[-1])
        def render(group):
            return 'Independent record '+token_hex(3)+'.\n'+head+json.dumps(group,separators=(',',':'))
        second=rows.copy();rng.shuffle(second)
        if second==rows:second=second[::-1]
        docs=[render(rows),render(second)]
        status='verified';newstatus=None;fact=g['facts'];newfact=None
        if i in [1,3,4]:docs.append(render(list(reversed(rows))))
        if i in (2,3):case['pre_update']=dict(index=1,text=render(list(reversed(second))))
        if i==4:
            case['followup']=dict(index=1,text=render(second[:-1]));newstatus='clarification_required'
        if i==5:docs[1]='The second register has not arrived.';status='clarification_required'
        if i==6:docs[1]=docs[1][:-3];status='clarification_required'
        if i==7:
            changed=[r.copy() for r in second];changed[0][2]+=1;changed[0][4]=round(changed[0][2]/changed[0][3],5)
            docs[1]=render(changed);status='clarification_required'
        if i==8:docs[1]=render(second+[second[0]]);status='clarification_required'
        if i==9:case['required']=['value','policy_scope'];status='prepare_rejected'
        if i==10:case.update(purpose='ordinary_choice',question='Which desk handles the ticket?');status='prepare_rejected'
        if i==11:
            case.update(purpose='ordinary_choice',question='Which desk handles the ticket?')
            docs=['The single active routing row for ticket '+token_hex(4)+' assigns it to the South desk.'];status='model'
        if i==12:
            # These are two semantic truths in distinct versions of one of the independently scoped source entities.
            case['followup']=dict(index=0,text=render(second));newstatus='verified';newfact=fact
        if i==13:
            case['followup']=dict(index=1,text='No revised values available.');newstatus='clarification_required'
        case['documents']=docs
        gold.append(dict(id=case['id'],expected=status,facts=fact if status=='verified' else None,
                         after_revision=newstatus,after_facts=newfact))
        items.append(case)
    rng.shuffle(items);rng.shuffle(gold);PANEL.mkdir(parents=True,exist_ok=True)
    previous=OUT.parent/'remediation-027/blind/questions.json';old=read(previous)
    assert len({q['id'] for q in items})==14 and not ({d for q in items for d in q['documents']} & {d for q in old for d in q['documents']})
    plain=wire(dict(salt=token_hex(32),rows=gold));key=token_bytes(32);nonce=token_bytes(12)
    write(PANEL/'questions.json',wire(items));write(PANEL/'oracle.bin',nonce+AESGCM(key).encrypt(nonce,plain,AAD))
    KEY.parent.mkdir(parents=True,exist_ok=True);write(KEY,win32crypt.CryptProtectData(key,'EAIEF multisource 028',None,None,None,0))
    rule=['All 16 committed 027 questions run again on 028 as open regression. New decisions use 14 never-before-submitted sources and separately committed gold.',
          'Eligible matching tables, including permuted and mixed source revisions, must produce the exact six rational values and all participating source witnesses. Conflicting, absent, repeated or truncated contributing source tables on a valid required binding must explicitly clarify with no model send.',
          'Verify stale-source refusal, revised valid and revised conflicting values, every withdrawal, the unfulfilled nonvalue required kind, and duplicate hard value for ordinary callers. A single ordinary choice must still use the native receiver. No promotion from model selection alone.']
    write(dst,wire(dict(registered_at=now(),public=ref(PANEL/'questions.json'),prior_questions=ref(previous),prior_scoring=ref(OUT.parent/'remediation-027/review/blind-recalculation.json'),
                        program=ref(Path(__file__).resolve()),base_generator=ref(Path(__file__).with_name('verify_system_delivery_seal_027.py')),
                        sealed_gold=ref(PANEL/'oracle.bin'),plaintext_sha256=sha256(plain).hexdigest(),rule=rule)))
    return ref(dst)


if __name__=='__main__':print(register())
