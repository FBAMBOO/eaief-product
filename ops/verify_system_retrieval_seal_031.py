"""Commit source-controlled, counterfactual retrieval questions before either model is measured."""
from hashlib import sha256
import os
from pathlib import Path
from secrets import SystemRandom, token_bytes, token_hex
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_policy_seal import now,wire,write
from verify_system_reuse import OUT, checked, read, ref

BASE=OUT.parent/'remediation-031'
PANEL=BASE/'blind'
KEY=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/retrieval-interference-031.dpapi'
AAD=b'EAIEF 031 independent retrieval counterfactual study'


def material(domain,condition,case,state,rng):
    other=case+'-archive'
    if domain=='allocation':
        cap=rng['cap']
        question=f'Additional verification.Each inspection of {case} uses one slot. With a limit of {cap}, start one more inspection only if at least one slot remains. What is the supported next step?'
        facts=lambda n:f'Inspections already used for {case}: {n}.'
        options=['Schedule one further inspection.','Close the inspection cycle.','Request the current inspection count.']
        values=[cap-1,cap]
        distract=f'Remote queue {other}: {cap+4} inspections complete. Its limit is unrelated to this queue.'
    elif domain=='eligibility':
        question=f'Review of the calibre.The eligibility rule for {case} counts supervised client hours and excludes classroom hours. How should the current entry be recorded?'
        facts=lambda v:f'Current entry for {case}: {v}; duration {rng["hours"]} hours.'
        options=['Post to the eligible-hours ledger.','Post to the excluded-hours ledger.','Request the activity type for this entry.']
        values=['supervised client work','classroom study']
        distract=f'Archived entry {other}: classroom study, {rng["hours"]+3} hours. Training seats were reserved last week.'
    else:
        question=f'Release of reports.For revision {case}, publication requires a completed impact review and a signed release record. If a prerequisite is explicitly absent, hold it. What disposition is supported?'
        facts=lambda v:f'Revision {case}: impact review completed; release signature {v}.'
        options=['Publish this reviewed revision.','Hold this revision for its missing prerequisite.','Request the current release record.']
        values=['verified','absent']
        distract=f'Revision {other} passed compilation and was distributed with an older signature. Its charts are archived.'
    source=['Register extract for the current review.', distract]
    actual=facts(values[state])
    if condition=='decisive':
        source.append(actual)
        answer=state
    elif condition=='distractor':
        question+=' The current request records the following observation. '+actual
        source.append(f'Prior-quarter dashboard: queue size {rng["cap"]*3}, average duration {rng["hours"]} hours. Attribution remained open.')
        answer=state
    else:
        source.append(f'Cross-check completed for {other}. The register contains no current entry for {case}.')
        answer=2
    source.append('Historical statistics follow.')
    for day in range(1,10):
        source.append(f'Archive {day:02d} | unrelated district {rng["hours"]} | booked {rng["cap"]+day} | reviewed {day+2} | reporting snapshot closed.')
    record='\n'.join(source)
    assert len(record)>640 and (condition!='decisive' or actual in record[:640])
    return question,record,options,answer


def register():
    destination=PANEL/'commitment.json'
    if destination.exists():
        data=read(destination)
        assert data['program']==ref(Path(__file__).resolve()) and checked(data['public']) and checked(data['sealed_gold'])
        return ref(destination)
    PANEL.mkdir(parents=True,exist_ok=True)
    random=SystemRandom()
    questions=[];gold=[]
    for domain in ('allocation','eligibility','release'):
        for condition in ('decisive','distractor','insufficient'):
            pair=token_hex(7);case='R-'+token_hex(3).upper()
            order=random.sample([0,1,2],3)
            numbers=dict(cap=random.randint(4,15),hours=random.randint(2,8))
            for state in (0,1):
                ident='case-'+token_hex(8)
                q,record,opts,answer=material(domain,condition,case,state,numbers)
                if condition=='insufficient' and state:
                    record=record.replace('Prior','Previous').replace('Cross-check completed','Local reconciliation completed')
                orders=[[opts[order[(i+shift)%3]] for i in (0,1,2)] for shift in range(3)]
                questions.append(dict(id=ident,question=q,record=record,orders=orders))
                gold.append(dict(id=ident,pair=pair,domain=domain,condition=condition,state=state,
                                 target=opts[answer],no_source_supported=opts[answer if condition=='distractor' else 2]))
    random.shuffle(questions)
    write(PANEL/'questions.json',wire(questions))
    plain=wire(dict(salt=token_hex(24),items=gold))
    secret,nonce=token_bytes(32),token_bytes(12)
    write(PANEL/'oracle.bin',nonce+AESGCM(secret).encrypt(nonce,plain,AAD))
    KEY.parent.mkdir(parents=True,exist_ok=True)
    write(KEY,win32crypt.CryptProtectData(secret,'EAIEF independent blind 031',None,None,None,0))
    protocols={mode:ref(OUT.parent/f'evaluation/decision-matrix-{mode}-024/protocol.json') for mode in ('fixed','free')}
    write(destination,wire(dict(registered_at=now(),program=ref(Path(__file__).resolve()),
        public=ref(PANEL/'questions.json'),sealed_gold=ref(PANEL/'oracle.bin'),plaintext_sha256=sha256(plain).hexdigest(),
        original_protocols=protocols, comparator=ref(OUT.parent/'release-030/candidate/EAIEF-REF.zip'),
        design='18 new business states (three domains × decisive, distractor or insufficient material × two conditions), three order rotations with seeds 42/43/44, two source-length regimes (640 characters/natural), and full/no-retrieval. One 030 and one prospectively frozen successor; 216 native keys per archive. New question IDs and random values. Gold is not part of the candidate or delivered documents. No performance-based retries.',
        primary='Frozen original 24-task noninferiority criterion in BOTH regimes: resample task-paired seed means with random.Random(9246) for 10000 samples, indices 249 and 9749. Lower bound >= -0.05; >0 for superiority. Missing and truncated score zero. The overall trial is one requirement of the full signed gates.',
        blind='Report frozen-target accuracy per regime, arm and stratum, data-supported answers separately using the records actually available, harm/gain counts, order consistency and matched counterfactual reversals. For blind transfer of noninferiority apply the same margin and resampling to nine paired scenario families, with both twins and three orders kept together. Report full-minus-baseline for each version and candidate-full minus 030-full. This diagnostic study does not replace the frozen 24-task gate.',
        costs=dict(input_plus_reserved=1024,output=2,temperature=0,external_usd=0),
        custody='Open only after both archives and all observed deliveries have been sealed. Do not send results or the oracle to the developer before candidate freeze.')))
    return ref(destination)


if __name__=='__main__': print(register())
