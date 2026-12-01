"""Create independently randomized and committed ordinary business items for the two-weight comparison."""
from collections import Counter
from datetime import datetime,timezone
from hashlib import sha256
import json,os,sys
from pathlib import Path
from secrets import SystemRandom,token_bytes,token_hex
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,ref
from verify_system_policy_seal import wire,write

FOLDER=OUT.parent/'evaluation/weight-holdout-024'
AAD=b'EAIEF independent model-size holdout 024'

def content(rng,kind,name,situation,index):
    if kind=='queue':
        labels=rng.sample(['Juno','Vela','Lyra','Carina','Orion','Pavo','Vega','Mensa'],3)
        due=rng.sample(range(31,60),3);arrival=rng.sample(range(11,21),3)
        if situation==1:due[0]=due[1]=min(due)-1
        if situation==2:due=[due[0]]*3
        facts=list(zip(labels,due,arrival));rng.shuffle(facts)
        record=f'{name} files requests by lowest due day, breaking ties by smaller arrival number. '+', '.join(f'{label}: due {day}, arrival {order}' for label,day,order in facts)+'.'
        return record,'Which request goes first?',labels,min(facts,key=lambda f:(f[1],f[2]))[0]
    if kind=='inventory':
        boxes=rng.randrange(23,36);held=rng.randrange(4,8);spoiled=rng.randrange(2,5);incoming=rng.randrange(3,7)
        record=f'{name} counts {boxes} crates inside the warehouse. {held} of them are committed to existing orders and {spoiled} other crates are spoiled. Another {incoming} are at the supplier.'
        qs=['How many crates on site are available for a new order?','How many on-site crates are unavailable for a new order?','How many unspoiled crates are already at the warehouse?']
        answers=[boxes-held-spoiled,held+spoiled,boxes-spoiled];correct=answers[situation]
        options=rng.sample([k for k in set([boxes,boxes-held,boxes-spoiled,held+spoiled,boxes-held-spoiled,boxes+incoming])- {correct}],2)+[correct]
        return record,qs[situation],[f'{n} crates' for n in options],f'{correct} crates'
    if kind=='delivery':
        code=f'J{index}-{rng.randrange(110,990)}';rev=rng.randrange(11,18)
        cases=[f'The driver marked {code} arrived. The depot holds no acknowledgement for it.',f'The depot has a signed acknowledgement for {code}, issue {rev}.',f'The only depot acknowledgement is signed for {code}, issue {rev-1}.']
        record=f'{name} accepts only a depot acknowledgement for the requested order and issue. The request is {code}, issue {rev}. '+cases[situation]
        labels=['Acknowledge the requested issue','Record arrival as unconfirmed','File the acknowledgement under an earlier issue']
        return record,'What should the clerk do?',labels,labels[[1,0,2][situation]]
    boundary=rng.randrange(29,49);second=boundary+rng.randrange(3,6);day=[boundary-2,boundary,second+1][situation]
    labels=rng.sample(['North team','South team','East team','West team','Central team','Lake team','Hill team'],3)
    record=f'{name} assigns requests to the {labels[0]} until day {boundary-1}, to the {labels[1]} from day {boundary}, and to the {labels[2]} from day {second}.'
    return record,f'Which team owned a request received on day {day}?',labels,labels[situation]


def run():
    dst=FOLDER/'commitment.json'
    if dst.exists():return ref(dst)
    rng=SystemRandom();public=[];oracle=[]
    old=FOLDER.parent/'position-holdout-024/questions.json'
    old_records={x['record'] for x in json.loads(old.read_bytes())}
    for kind in ('queue','inventory','delivery','effective_date'):
        positions=[0,0,1,1,2,2];scenarios=[0,0,1,1,2,2];rng.shuffle(positions);rng.shuffle(scenarios)
        for index,(pos,scenario) in enumerate(zip(positions,scenarios)):
            name=rng.sample(['Bracken','Larch','Grove','Grayhill','Riverbend','Fieldstone','Hawthorn','Foxglove'],1)[0]
            record,q,options,correct=content(rng,kind,name,scenario,index)
            assert len((record+' '+q).split())<=50 and len(set(options))==3
            choices=[a for a in options if a!=correct];rng.shuffle(choices);choices.insert(pos,correct)
            ident='weight-'+token_hex(6);public.append(dict(id=ident,stratum=kind,question=q,record=record,options=choices))
            oracle.append(dict(id=ident,stratum=kind,letter='ABC'[pos],answer=correct))
    assert len({j['id'] for j in public})==len({j['record'] for j in public})==24 and not old_records.intersection(j['record'] for j in public)
    assert all(n==2 for n in Counter((j['stratum'],j['letter']) for j in oracle).values())
    rng.shuffle(public);oracle.sort(key=lambda j:j['id']);FOLDER.mkdir(exist_ok=True)
    plain=wire(dict(rows=oracle,salt=token_hex(32)));key=token_bytes(32);nonce=token_bytes(12)
    write(FOLDER/'questions.json',wire(public));write(FOLDER/'sealed-oracle.bin',nonce+AESGCM(key).encrypt(nonce,plain,AAD))
    keyfile=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/weight-holdout-024.dpapi'
    write(keyfile,win32crypt.CryptProtectData(key,'EAIEF model-size oracle',None,None,None,0))
    write(dst,wire(dict(revision='CR-F2-005',registered_at=datetime.now(timezone.utc).isoformat(),panel=ref(FOLDER/'questions.json'),previous_public=ref(old),oracle_ciphertext=ref(FOLDER/'sealed-oracle.bin'),oracle_plaintext_sha256=sha256(plain).hexdigest(),compiler=ref(Path(__file__).resolve()),population=24,strata=4,keys_per_stratum=6,correct_positions_per_stratum=[2,2,2],prior_exact_record_overlap=0,rule='One native observation per arm and question on the same authorized input. Gold release only after verifying sealed observations and normal withdrawal checks for all items, using separate procedures on a common local OS. No rerun for selection.')))
    return ref(dst)
if __name__=='__main__':print(run())
