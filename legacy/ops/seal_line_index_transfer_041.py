"""Commit a new mixed-format two-key business panel before the 041 projection runs."""
from itertools import permutations
import json
import os
from pathlib import Path
from secrets import SystemRandom, token_bytes, token_hex
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_policy_seal import now,wire,write
from verify_system_reuse import OUT,checked,read,ref

BASE=OUT.parent/'remediation-041'
PANEL=BASE/'blind/panel'
KEY=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/line-index-transfer-041.dpapi'
AAD=b'EAIEF independent six-sector line-record transfer 041'
# Each sector has its own subject, event, outcome, record convention and reading rule.
DOMAINS=(
    ('planetarium setup','projector','reel','dome signoff','focus','clear','soft','json'),
    ('municipal bell tuning','bell','casting','bench release','pitch','on pitch','under pitch','kv'),
    ('rink resurfacing','rink','shift','ice survey','depth','8 mm','4 mm','csv'),
    ('bookmobile dispatch','van','route','depot check','clearance','roadworthy','service due','prose'),
    ('archival paper repair','folio','batch','conservation entry','hinge','sound','loose','tsv'),
    ('theatrical costume fitting','garment','fitting','tailor signoff','sleeve','aligned','offset','nested'),
)
OPTIONS=('Send to desk K.','Send to desk M.','Send to desk P.')


def line(fmt,role,first,second,a,b,field,value):
    if fmt=='json':return role+' '+json.dumps({first:a,second:b,field:value},separators=(',',':'))
    if fmt=='kv':return f'{role} | {first}={a} | {second}={b} | {field}={value}'
    if fmt=='csv':return ','.join((role,a,b,value))
    if fmt=='prose':return f'{role}: the {first} tagged {a} completed {second} {b}; {field} was {value}.'
    if fmt=='tsv':return '\t'.join((role,a,b,value))
    if fmt=='nested':return role+' '+json.dumps({'job':{first:a,second:b},'measurement':{field:value}},separators=(',',':'))
    raise ValueError(fmt)


def seal():
    p=PANEL/'commitment.json'
    if p.exists():
        reg=read(p);assert reg['program']==ref(Path(__file__).resolve());checked(reg['sealed_gold']);checked(reg['public']);return ref(p)
    rng=SystemRandom();routes=list(permutations(OPTIONS));rng.shuffle(routes);cases=[];keys=[]
    for sector,(pass_route,fail_route,unknown) in zip(DOMAINS,routes,strict=True):
        domain,first,second,final,field,yes,no,fmt=sector
        family=token_hex(10);a='W-'+token_hex(4).upper();b='X-'+token_hex(4).upper();x='W-'+token_hex(4).upper();y='X-'+token_hex(4).upper()
        question=(f'The {domain} desk is processing {first} {a} and {second} {b}. Use the {final} for this combination. '
                  f"When its {field} is '{yes}', the routing is '{pass_route}' When it is '{no}', the routing is '{fail_route}' "
                  f"If the required reading has not been established, the routing is '{unknown}' Select the routing.")
        for i,stage in enumerate(('positive','negative','other','missing')):
            alternate=rng.choice((yes,no));v=(yes,no,alternate,alternate)[i]; contrary=no if v==yes else yes
            rows=[line(fmt,'planning estimate',first,second,a,b,field,contrary),line(fmt,'earlier inventory',first,second,x,y,field,alternate)]
            if stage in ('positive','negative'):
                rows.extend([line(fmt,final,first,second,a,b,field,v),line(fmt,final,first,second,a,y,field,contrary)])
            elif stage=='other':
                rows.extend([line(fmt,final,first,second,a,y,field,v),line(fmt,final,first,second,x,b,field,contrary)])
            else:
                rows.append(line(fmt,'scheduled inspection',first,second,a,b,field,'awaiting measurement'))
            rng.shuffle(rows)
            caption=(f'Register columns: entry, {first}, {second}, {field}.' if fmt in ('csv','tsv') else f'{domain.capitalize()} register extract.')
            record='\n'.join([caption,*rows]);assert len(record)<625
            while len(record)<1120:record+='\n'+f'Stores count {token_hex(3)}: {rng.randrange(7,69)} covers returned to the stockroom.'
            order=rng.sample(list(OPTIONS),3);ident='form-'+token_hex(9)
            cases.append(dict(id=ident,question=question,record=record,orders=[order[n:]+order[:n] for n in range(3)]))
            keys.append(dict(id=ident,pair=family,domain=domain,condition='decisive' if stage in ('positive','negative') else stage,state=stage,
                             target=(pass_route,fail_route,unknown,unknown)[i],no_source_supported=unknown,record_format=fmt))
    rng.shuffle(cases);rng.shuffle(keys);PANEL.mkdir(parents=True,exist_ok=True)
    write(PANEL/'questions.json',wire(cases));clear=wire(dict(salt=token_hex(32),items=keys));secret,nonce=token_bytes(32),token_bytes(12)
    write(PANEL/'oracle.bin',nonce+AESGCM(secret).encrypt(nonce,clear,AAD)); KEY.parent.mkdir(parents=True,exist_ok=True)
    write(KEY,win32crypt.CryptProtectData(secret,'EAIEF independent business transfer 041',None,None,None,0))
    from hashlib import sha256
    descriptor=ref(OUT.parent/'remediation-040/order-capability/trial-weight-registration.json');subject=read(checked(descriptor))
    write(p,wire(dict(registered_at=now(),program=ref(Path(__file__).resolve()),public=ref(PANEL/'questions.json'),sealed_gold=ref(PANEL/'oracle.bin'),
        plaintext_sha256=sha256(clear).hexdigest(),anchor_package=subject['candidate'],descriptor=descriptor,model_sha256=subject['assets']['weights'],
        domains=6,states_each=4,orders=3,regimes=['fixed','free'],formats=['flat JSON','labeled columns','comma-delimited','narrative','tab-delimited','nested JSON'],
        outcome='Three neutral desk routes with identical character lengths; use each in each semantic role in two sectors and rotate the entire options list for every case. All records and locators are new. No answers accompany the isolated product worker.',
        acceptance='For each budget, per-arm 72 keys, bootstrap six paired business families (10000, seed 9246, two-sided 95% lower bound >= -0.05, no rounding). Score every absent or truncated answer as wrong. Evaluate source-matched positive, negative, wrong-combination and unverified cases. Retain predecessor and no-retrieval results plus paired opposite facts. An experimental result cannot supersede the original gate or qualification procedures.')))
    return ref(p)


if __name__=='__main__':print(seal())
