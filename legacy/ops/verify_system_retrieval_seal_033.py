"""Register a small new blind end-to-end business and delivery panel for the merge."""
from hashlib import sha256
import os
from pathlib import Path
from secrets import SystemRandom,token_hex,token_bytes
import sys
from zipfile import ZipFile
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_retrieval_seal_032 import near_record
from verify_system_policy_seal import now,wire,write
from verify_system_reuse import OUT,read,ref,checked

BASE=OUT.parent/'remediation-033';PANEL=BASE/'blind'
KEY=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/retrieval-merge-033.dpapi'
AAD=b'EAIEF independent 033 integration holdout'


def register():
    dst=PANEL/'commitment.json'
    if dst.exists():
        d=read(dst);assert d['program']==ref(Path(__file__).resolve()) and checked(d['sealed_gold']) and checked(d['public'])
        return ref(dst)
    rand=SystemRandom();questions=[];gold=[];old=OUT.parent/'release-030/candidate/EAIEF-REF.zip'
    with ZipFile(old) as z:
        mod={};exec(compile(z.read('src/eaief/context/choices.py'),'<pinned-legacy-renderer>','exec'),mod)
    for domain in ('freight','calibration','licence'):
        ident=token_hex(4).upper();family=token_hex(7);cap=rand.randint(21,76)
        if domain=='freight':
            q=f'Order {ident} may ship by ordinary freight when the measured pallet weighs at most {cap} kilograms. A heavier pallet needs a lift vehicle. Which routing decision is supported?'
            facts=[f'Weigh ticket for {ident}: {cap-2} kilograms.',f'Weigh ticket for {ident}: {cap+2} kilograms.']
            ops=['Assign ordinary freight.','Reserve the lift vehicle.','Obtain the current weigh ticket.']
        elif domain=='calibration':
            q=f'Instrument {ident} can return to service when its current calibration is within a limit of {cap} microns. A larger error requires adjustment. Which action follows from the available evidence?'
            facts=[f'Current calibration of {ident}: error {cap-3} microns.',f'Current calibration of {ident}: error {cap+4} microns.']
            ops=['Return the instrument to service.','Send the instrument for adjustment.','Obtain a current calibration reading.']
        else:
            q=f'Permit {ident} authorizes a performance only when the current venue is listed on that permit. An expressly unlisted venue needs an amendment. Which decision is supported?'
            facts=[f'Permit register for {ident}: current venue is listed.',f'Permit register for {ident}: current venue is unlisted.']
            ops=['Confirm the performance booking.','Request a permit amendment.','Obtain the current venue register.']
        order=rand.sample(ops,len(ops));orders=[order[i:]+order[:i] for i in range(3)]
        for j,condition in enumerate(('decisive','decisive','distractor','insufficient')):
            k='merge-'+token_hex(7);question=q;target=j if j<2 else 0 if j==2 else 2
            text='Attached extracts, ordered by recording time.\nOther file '+ident+'-OLD records a different request and remains archived.\n'
            if j<2:text+=facts[j]
            elif j==2:
                question+=' The current request itself includes this observation. '+facts[0]
                text+='This file only supplies prior counts from an unrelated office.'
            else:text+='The dated extracts contain no current measurement or listing for this request.'
            text+='\nArchived branch totals, retained for reconciliation.\n'+'\n'.join(f'Prior cycle {n}: returns {rand.randint(2,59)}, office {rand.randint(1,50)}.' for n in range(30))
            desired=1022 if j==0 else 1260 if j==1 else None
            if desired:text,_=near_record(mod['choice_prompt'],question,text,orders,k,desired,rand)
            questions.append(dict(id=k,question=question,record=text,orders=orders))
            gold.append(dict(id=k,pair=family,domain=domain,condition=condition,state=j,target=ops[target],
                             no_source_supported=ops[target if condition=='distractor' else 2],free_legacy_compact=desired))
    rand.shuffle(questions);PANEL.mkdir(parents=True,exist_ok=True);write(PANEL/'questions.json',wire(questions))
    secret,nonce=token_bytes(32),token_bytes(12);plain=wire(dict(salt=token_hex(24),items=gold))
    write(PANEL/'oracle.bin',nonce+AESGCM(secret).encrypt(nonce,plain,AAD));KEY.parent.mkdir(parents=True,exist_ok=True)
    write(KEY,win32crypt.CryptProtectData(secret,'EAIEF 033 independent merge holdout',None,None,None,0))
    prior=ref(OUT.parent/'remediation-032/blind/commitment.json');protocol=read(checked(prior))
    write(dst,wire(dict(registered_at=now(),public=ref(PANEL/'questions.json'),sealed_gold=ref(PANEL/'oracle.bin'),plaintext_sha256=sha256(plain).hexdigest(),
        program=ref(Path(__file__).resolve()),prior_panel=prior,legacy=ref(old),source_of_semantics=protocol['comparator'],
        source_of_fallback=ref(OUT.parent/'release-032/candidate/EAIEF-REF.zip'),original_protocols=protocol['original_protocols'],
        design='12 previously unseen business states in three independent domains: conflicting twins, irrelevant retrieval and insufficient evidence. Three rotations with seeds 42/43/44, both original budget regimes, full and baseline. 144 keys per archive for 031 and 033. Six natural long inputs at legacy compact 1022 and 1260; fixed-source alternatives included. Original prior 032 panel separately replayed in 033, 216 keys.',
        rule='Original 288-key gate remains primary; both regimes require lower paired task-family CI >= -0.05. On fresh and regression panels, report frozen and visible-evidence correctness, per-stratum transitions and same CI on natural family clusters. A sample of three families is diagnostic. Count all refusals wrong; separately require zero over-budget/withdrawn sends, all feasible legacy inputs delivered, and all genuine over-budget inputs denied.',
        agreement='For both panels compare exact 031/033 delivered document fields, source SQL, option order, and prompts/token IDs/material model settings and chosen letter whenever 031 normal layout fits. Distinguish changed authorized near-budget fallback, true overflow and truncation. Do not update semantic competence claims from an engineering merge. Open the new oracle only after both archives and complete observations are sealed.')))
    return ref(dst)


if __name__=='__main__':print(register())
