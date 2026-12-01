"""Seal a new blinded set before evaluation of the alternative weight's retrieval effect."""
from hashlib import sha256
import os
from pathlib import Path
from secrets import SystemRandom,token_hex,token_bytes
import sys
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_policy_seal import now,wire,write
from verify_system_reuse import OUT,read,ref,checked
from verify_system_weight_gate_033 import BASE,SUPPLY,TRIAL,HASH

PANEL=BASE/'blind'
KEY=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/alternative-weight-033.dpapi'
AAD=b'EAIEF independent 1.5B heldout retrieval comparison'
DOMAINS=(
 ('water','residual chlorine','ppm','Release the water batch.','Route the batch for treatment.'),
 ('print','bundle thickness','millimetres','Assign the ordinary binder.','Assign the reinforced binder.'),
 ('ceramic','kiln variation','degrees','Release the kiln cycle.','Repeat the firing check.'),
 ('rail','wheel wear','millimetres','Return the wheel to service.','Route the wheel for machining.'),
 ('lighting','circuit load','amps','Keep the current circuit assignment.','Allocate a second circuit.'),
 ('paper','surface variation','points','Accept the paper roll.','Send the roll for regrading.'))


def register():
    dst=PANEL/'commitment.json'
    if dst.exists():
        d=read(dst);assert d['program']==ref(Path(__file__).resolve()) and checked(d['public']) and checked(d['sealed_gold'])
        return ref(dst)
    rand=SystemRandom();qs=[];gold=[]
    for domain,measure,units,low,high in DOMAINS:
        family=token_hex(8);case='LOT-'+token_hex(4).upper();limit=rand.randint(11,67)
        opts=[low,high,'Request the current measurement.'];rotation=rand.sample(opts,3)
        orders=[rotation[i:]+rotation[:i] for i in range(3)]
        base=(f'For {case} the {measure} limit is {limit} {units}. At or below this limit the action is "{low}" '
              f'Above it the action is "{high}" Which action is supported for this lot?')
        for state,cond in enumerate(('decisive','decisive','distractor','insufficient')):
            ident='weight-'+token_hex(8);answer=state if state<2 else (0 if state==2 else 2)
            val=limit-rand.randint(1,5) if answer==0 else limit+rand.randint(1,5)
            observation=f'Current instrument reading for {case}: {val} {units}.'
            q=base+(' The request reports this observation. '+observation if cond=='distractor' else '')
            doc=[f'Official worksheet for {case}.',f'Archived reading for {case}-PREV: {2*limit} {units}.']
            if cond=='decisive':doc.append(observation)
            elif cond=='distractor':doc.append('These pages list historical site activity only.')
            else:doc.append('The supplied worksheet contains no measurement from the current lot.')
            doc+=['Archived office visits by week.']+[f'Week {w}: registered visits {rand.randint(1,35)}, corrections {rand.randint(1,4)}.' for w in range(1,22)]
            record='\n'.join(doc);assert len(record)>640
            qs.append(dict(id=ident,question=q,record=record,orders=orders))
            gold.append(dict(id=ident,pair=family,domain=domain,condition=cond,state=state,target=opts[answer],
                             no_source_supported=opts[answer if cond=='distractor' else 2]))
    rand.shuffle(qs);PANEL.mkdir(parents=True,exist_ok=True)
    write(PANEL/'questions.json',wire(qs));secret,nonce=token_bytes(32),token_bytes(12);plain=wire(dict(salt=token_hex(24),items=gold))
    write(PANEL/'oracle.bin',nonce+AESGCM(secret).encrypt(nonce,plain,AAD));KEY.parent.mkdir(parents=True,exist_ok=True)
    write(KEY,win32crypt.CryptProtectData(secret,'EAIEF 033 alternative weight holdout',None,None,None,0))
    original_protocols={m:ref(OUT.parent/f'evaluation/decision-matrix-{m}-024/protocol.json') for m in ('fixed','free')}
    write(dst,wire(dict(registered_at=now(),program=ref(Path(__file__).resolve()),public=ref(PANEL/'questions.json'),sealed_gold=ref(PANEL/'oracle.bin'),
        plaintext_sha256=sha256(plain).hexdigest(),original_protocols=original_protocols,candidate=ref(OUT.parent/'release-033/candidate/EAIEF-REF.zip'),
        supply=ref(SUPPLY),trial_weight=ref(TRIAL),model_sha256=HASH,
        design='Fresh external-to-implementation synthetic holdout, 24 cases: six new process families, four conditions each (two conflicting source states, irrelevant retrieval with a fact in the request, insufficient information). Three cyclic option presentations/seeds 42,43,44. Fixed first 640 source characters / free approved record; both full/no retrieval. One submitted choice per key with frozen total 1024/output 2; one identical 1.5B object across both arms. 288 keys.',
        trigger='Run after independent noninferiority succeeds on the original fixed and free 24-task gate for this weight; defer holdout execution if original criterion fails. Do not inspect gold before raw holdout seal.',
        rule='Count withheld/truncated as incorrect. For each regime compare full-minus-baseline using family averages, seed 9246 and 10000 with-replacement bootstrap draws, indices 249 and 9749; lower bound >= -0.05 in each. Report stratum accuracies, simultaneous correct reversals, and lack-of-evidence behavior. This six-family transfer study and the original gate do not alone establish F3 or F4 acceptance.')))
    return ref(dst)


if __name__=='__main__':print(register())
