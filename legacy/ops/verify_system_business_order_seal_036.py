"""Prospectively seal semantic transfer cases for a possible order-only candidate."""
from hashlib import sha256
import os
from pathlib import Path
from secrets import SystemRandom,token_bytes,token_hex
import sys
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_policy_seal import now,wire,write
from verify_system_reuse import OUT,checked,read,ref

BASE=OUT.parent/'remediation-036';PANEL=BASE/'blind'
KEY=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/business-order-036.dpapi'
AAD=b'EAIEF prospective 036 evidence judgment study'


def register():
    dst=PANEL/'commitment.json'
    if dst.exists():
        d=read(dst);assert d['program']==ref(Path(__file__).resolve()) and checked(d['sealed_gold']) and checked(d['public'])
        return ref(dst)
    rng=SystemRandom();cases=[];gold=[]
    for domain in ('ticket_exchange','stipend','pallet_return'):
        family=token_hex(8);case='job-'+token_hex(4);x=rng.randint(13,51);gap=rng.randint(2,9)
        if domain=='ticket_exchange':
            question=f'Ticket exchange {case} uses ordinary settlement when the old and new fares match; a difference needs a fare adjustment. What action is supported?'
            facts=[f'Current fare comparison for {case}: surrendered fare {x}, replacement fare {v}.' for v in (x,x+gap)]
            missing=f'Current fare comparison for {case}: surrendered fare {x}; replacement fare pending.'
            opts=['Settle the exchange at the original fare.','Open a fare adjustment.','Obtain the missing fare comparison.']
        elif domain=='stipend':
            question=f'Stipend claim {case} qualifies when sponsorship was recorded on or before enrollment day. Later sponsorship needs an exception review. Which disposition follows?'
            facts=[f'Current claim {case}: sponsorship day {v}, enrollment day {x}.' for v in (x-gap,x+gap)]
            missing=f'Current claim {case}: enrollment day {x}; sponsorship date has not been supplied.'
            opts=['Post the stipend under the standard rule.','Send the claim for exception review.','Obtain the sponsorship date.']
        else:
            question=f'For pallet return {case}, an intact seal permits normal return handling. A documented broken seal requires a damage inspection. Which next step is warranted?'
            facts=[f'Signed return observation for {case}: seal {v}.' for v in ('intact','broken')]
            missing=f'Signed return observation for {case}: pallet counted; seal condition blank.'
            opts=['Accept into the normal return queue.','Schedule a damage inspection.','Obtain the seal observation.']
        order=rng.sample(opts,3);orders=[order[i:]+order[:i] for i in range(3)]
        for state,cond in enumerate(('decisive','decisive','distractor','insufficient')):
            ident='order-'+token_hex(8);q=question;answer=state if state<2 else (0 if state==2 else 2)
            record=['Session history: local reviewer reopened the register.','Coverage: lookup completed for this request. Lookup completion only establishes that a source was read.',
                    f'Archived request {case}-OLD closed at cycle {x+gap}; its business outcome belongs to the prior request.']
            if state<2:record.append(facts[state])
            elif state==2:
                q+=' The current request itself reports this fact. '+facts[0];record.append('The retrieved notes concern office activity only.')
            else:record.append(missing)
            record+=['Other office activity, reported by cycle:']+[f'Closed cycle {j}: transfers {rng.randint(1,73)}, callbacks {rng.randint(1,25)}, branch {rng.randint(2,18)}.' for j in range(18)]
            text='\n'.join(record);assert len(text)>640 and (state>=2 or facts[state] in text[:640])
            cases.append(dict(id=ident,question=q,record=text,orders=orders))
            gold.append(dict(id=ident,pair=family,domain=domain,condition=cond,state=state,target=opts[answer],no_source_supported=opts[answer if state==2 else 2]))
    rng.shuffle(cases);PANEL.mkdir(parents=True,exist_ok=True);write(PANEL/'questions.json',wire(cases))
    secret,nonce=token_bytes(32),token_bytes(12);plain=wire(dict(salt=token_hex(24),items=gold))
    write(PANEL/'oracle.bin',nonce+AESGCM(secret).encrypt(nonce,plain,AAD));KEY.parent.mkdir(parents=True,exist_ok=True)
    write(KEY,win32crypt.CryptProtectData(secret,'EAIEF 036 semantic transfer holdout',None,None,None,0))
    protocols={m:ref(OUT.parent/f'evaluation/decision-matrix-{m}-024/protocol.json') for m in ('fixed','free')}
    write(dst,wire(dict(registered_at=now(),program=ref(Path(__file__).resolve()),public=ref(PANEL/'questions.json'),sealed_gold=ref(PANEL/'oracle.bin'),
        plaintext_sha256=sha256(plain).hexdigest(),original_protocols=protocols,semantics_anchor=ref(OUT.parent/'release-034/candidate/EAIEF-REF.zip'),
        model_sha256=read(checked(protocols['fixed']))['model_sha256'],
        design='12 fresh business states (ticket settlement, grant timing and returned goods). Opposite source-only facts, irrelevant retrieval with a stated observation, and an incomplete required field. Three cyclic option rotations with seeds 42/43/44, original fixed/free budgets, both true retrieval and matched no-retrieval, producing 144 keys per candidate. All decisive fields fit the fixed 640-character source window. Use same licensed 0.5B object, real native receipts and independent source/byte verification.',
        trigger='No model measurement or unsealing for this panel unless the order intervention qualifies on its preregistered independent development criteria and the candidate is formally frozen. Preserve the existing business release gates.',
        rule='Per regime report frozen correctness and visible-evidence correctness, gained/lost discordances, simultaneous correct counterfactuals and missing-field results. Bootstrap paired differences grouped by the three domain families, resample 10000 times at seed 9246, sorted indices 249/9749; lower bound >= -0.05 in each regime. Report separate candidate-full minus unchanged-reference-full. Missing or truncated evaluations count zero. Keep broad original 24-task two-regime criterion separate.')))
    return ref(dst)


if __name__=='__main__':print(register())
