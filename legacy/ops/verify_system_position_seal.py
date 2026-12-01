"""Independently create and commit a position-balanced ordinary-business panel."""
from datetime import datetime,timezone
from hashlib import sha256
import os
from pathlib import Path
from secrets import SystemRandom,token_bytes,token_hex
import sys
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,ref
from verify_system_policy_seal import wire,write

FOLDER=OUT.parent/'evaluation/position-holdout-024'
AAD=b'EAIEF position holdout 024'

def run():
    if (FOLDER/'commitment.json').exists():
        print(ref(FOLDER/'commitment.json'));return
    rng=SystemRandom();public=[];gold=[]
    for kind in ('queue','inventory','delivery','effective_date'):
        positions=[0,0,1,1,2,2];rng.shuffle(positions)
        scenarios=[0,1,2,0,1,2];rng.shuffle(scenarios)
        for i,(pos,scenario) in enumerate(zip(positions,scenarios)):
            name=rng.choice(['Alder','Birch','Reed','Willow','Cedar','Elm'])
            if kind=='queue':
                codes=rng.sample(['Oak','Ash','Fir','Yew','Pine','Palm'],3)
                due=rng.sample(range(10,27),3);rank=rng.sample([1,2,3],3)
                if scenario==1:due[0]=due[1]=min(due)-2
                if scenario==2: due=[due[0]]*3
                facts=list(zip(codes,due,rank));rng.shuffle(facts)
                record='The queue considers the earliest due day first. A tie goes to the smaller sequence number. '+', '.join(f'{c}: day {d}, sequence {s}' for c,d,s in facts)+'.'
                question=f'Which ticket should {name} review next?'
                options=[f'Review ticket {c}.' for c in codes];value=min(facts,key=lambda x:(x[1],x[2]))[0];answer=f'Review ticket {value}.'
            elif kind=='inventory':
                shelf=rng.randrange(7,19);reserved=rng.randrange(1,5);damaged=rng.randrange(1,3);pending=rng.randrange(2,6)
                available=shelf-reserved-damaged
                record=f'{name} has {shelf} cartons on site. Of these, {reserved} are reserved and {damaged} others are damaged. There are {pending} unopened cartons still in transit.'
                if scenario==0:question='How many cartons are ready to ship to a new customer now?';correct=available
                elif scenario==1:question='How many on-site cartons cannot be promised to a new customer?';correct=reserved+damaged
                else:question='How many undamaged cartons are physically on site, including reservations?';correct=shelf-damaged
                choices=rng.sample([v for v in range(1,shelf+pending+2) if v!=correct],2)
                options=[f'{v} cartons.' for v in [correct]+choices];answer=f'{correct} cartons.'
            elif kind=='delivery':
                order='R'+str(rng.randrange(1100,9000));version=rng.randrange(2,9)
                statement=[f'The carrier scanned {order}. The receiving dock has no record for version {version}.', f'The receiving dock signed order {order} version {version}. The dispatch record has the same order and version.',f'The receiving dock signed order {order} version {version-1}. Dispatch now requests confirmation for version {version}.'][scenario]
                rule='Dock confirmation requires its signed entry for the same order and version.'
                record=rule+' '+statement
                question=f'What should {name} record for this dispatch?'
                options=['Delivery confirmed for the requested version.','Carrier scan only; destination receipt is pending.','Receipt belongs to an older version.']
                answer=options[[1,0,2][scenario]]
            else:
                boundary=rng.randrange(9,22);day=[boundary-1,boundary,boundary+3][scenario]
                routes=rng.sample(['Red desk','Teal desk','Gray desk','Lime desk','Gold desk','Blue desk'],3)
                known=boundary+2
                record=f'{name} routes forms to {routes[0]} before day {boundary}. Starting day {boundary}, use {routes[1]}. A later notice effective on day {known} replaces it with {routes[2]}.'
                question=f'Which desk handles a form filed on day {day}?'
                options=routes[:];answer=routes[scenario]
            assert len((record+' '+question).split())<=50 and len(set(options))==3 and answer in options
            distractors=[v for v in options if v!=answer];rng.shuffle(distractors);distractors.insert(pos,answer)
            ident='item-'+token_hex(5)
            public.append(dict(id=ident,stratum=kind,question=question,record=record,options=distractors))
            gold.append(dict(id=ident,stratum=kind,letter='ABC'[pos],answer=answer))
    rng.shuffle(public);gold.sort(key=lambda r:r['id'])
    assert len({r['id'] for r in public})==24
    FOLDER.mkdir(exist_ok=True)
    now=datetime.now(timezone.utc).isoformat()
    plain=wire(dict(rows=gold,salt=token_hex(32)))
    key=token_bytes(32);nonce=token_bytes(12)
    write(FOLDER/'questions.json',wire(public));write(FOLDER/'sealed-oracle.bin',nonce+AESGCM(key).encrypt(nonce,plain,AAD))
    home=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles';home.mkdir(parents=True,exist_ok=True)
    write(home/'position-holdout-024.dpapi',win32crypt.CryptProtectData(key,'EAIEF position gold',None,None,None,0))
    write(FOLDER/'commitment.json',wire(dict(revision='CR-F2-005',registered_at=now,panel=ref(FOLDER/'questions.json'),oracle_ciphertext=ref(FOLDER/'sealed-oracle.bin'),oracle_plaintext_sha256=sha256(plain).hexdigest(),compiler=ref(Path(__file__).resolve()),population=24,strata=4,keys_per_stratum=6,options=3,correct_positions_per_stratum=[2,2,2],rule='Fresh synthetic items for the position comparison only. Independent evaluator creates and commits answers before either arm predicts. Gold release requires all 144 sealed model and zero-contact guard observations. Common OS identity, separate procedures.')))
    print(ref(FOLDER/'commitment.json'))

if __name__=='__main__':run()
