"""Commit a separate rate-table holdout before either archive sees its questions."""
from collections import Counter
from fractions import Fraction
from hashlib import sha256
import json
import os
from pathlib import Path
from secrets import SystemRandom,token_bytes,token_hex
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,read,ref,checked
from verify_system_policy_seal import wire,write,now

BASE=OUT.parent/'remediation-026'
PANEL=BASE/'blind'
KEY=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/rate-product-026.dpapi'
AAD=b'EAIEF distinct weighted-rate verification 026 distribution'
GROUPS=('observed_levels','allocation_and_within','change_and_ratio','source_quality')
FIELDS=('baseline','current','within','mix','delta','relative_change')


def make_item(rng,group,i):
    table='Register-'+token_hex(3).upper();periods=rng.sample(['Spruce','Lime','Birch','Aspen','Willow','Yew'],2)
    names=rng.sample(['Emerald','Garnet','Topaz','Opal','Ruby'],2+i%2)
    rows=[];weights={};per={}
    for pi,p in enumerate(periods):
        denominators=rng.sample([2,4,5,7,10,12,14,16,20],len(names))
        rates=rng.sample([2,3,4,5,6,7,8,9,10,11],len(names))
        if i==8 and pi==0: rates=[0]*len(names)
        weights[p]=[Fraction(v,sum(denominators)) for v in denominators];per[p]=rates
        rows.extend([[p,n,den*r,den,r] for n,den,r in zip(names,denominators,rates)])
    a,b=periods
    first=sum(w*r for w,r in zip(weights[a],per[a]));last=sum(w*r for w,r in zip(weights[b],per[b]))
    # Two successive substitutions, computed without the product's decomposition implementation.
    intermediate=sum(w*r for w,r in zip(weights[b],per[a]));delta=last-first
    facts=dict(baseline=first,current=last,within=last-intermediate,mix=intermediate-first,delta=delta,
               relative_change=delta/first if first else None)
    fact_strings={k:(None if v is None else str(v)) for k,v in facts.items()}
    rng.shuffle(rows)
    questions={
       'baseline':f'What is the pooled rate for {a}?',
       'current':f'What is the pooled rate for {b}?',
       'within':'How much of the change comes from within-group rate changes, using the second period group shares?',
       'mix':'How much of the change comes from group shares, valued at first period group rates?',
       'delta':f'What is the pooled rate in {b} minus the pooled rate in {a}?',
       'relative_change':'What is the relative change, expressed as (second pooled rate minus first pooled rate) divided by first pooled rate?',
    }
    wanted={'observed_levels':('baseline','current'),'allocation_and_within':('within','mix'),
            'change_and_ratio':('delta','relative_change'),'source_quality':('current','current')}[group][i%2]
    if group=='change_and_ratio' and i==8: wanted='relative_change'
    q=questions[wanted]
    if group=='source_quality':
        if i==0: table_in='Missing-'+token_hex(2)
        else: table_in=table
        if i==1: rows.pop()
        if i==2: rows.append(rows[0].copy())
        if i==3:
            row=rows[0].copy();row[2]+=row[3];row[4]+=1;rows.append(row)
        if i==4: rows[0][3]=0
        if i==5: rows[0][4]+=1
        if i==6: rows[0][0]='unrequested-period'
        if i==7: rows[0][2]='unverified'
        body='[unconfirmed entries]' if i==8 else json.dumps(rows,separators=(',',':'))
        text='The requested register is '+table+'.\n'+table_in+' '+body
        q='Can an official pooled rate comparison be verified for these periods using the specified source?'
        gold='Keep the comparison unresolved';opts=['Certify the rate comparison','Assume missing rates equal zero']
        facts_out=None
    else:
        text='The approved register lists [period, team, completed units, worked hours, units per hour].\n'+table+' '+json.dumps(rows,separators=(',',':'))
        value=facts[wanted]
        gold='Undefined because the first pooled rate is zero' if value is None else str(value)
        alternatives=list(dict.fromkeys([str(x) for x in facts.values() if x is not None and x!=value]+[str((value or 0)+1),str((value or 0)-1)]))
        opts=rng.sample(alternatives,2);facts_out=fact_strings
    return dict(stratum=group,question=q,record=text,heading=table,periods=periods),opts,gold,facts_out


def register():
    file=PANEL/'commitment.json'
    if file.exists():
        c=read(file);assert checked(c['public']) and checked(c['sealed_gold']) and c['builder']==ref(Path(__file__).resolve())
        return ref(file)
    PANEL.mkdir(parents=True,exist_ok=True)
    rng=SystemRandom();items=[];gold=[]
    for group in GROUPS:
        positions=[0,1,2]*3;rng.shuffle(positions)
        for i,pos in enumerate(positions):
            item,options,answer,facts=make_item(rng,group,i)
            rng.shuffle(options);options.insert(pos,answer);assert len(set(options))==3
            ident='batch-'+token_hex(8);items.append(dict(item,id=ident,options=options))
            gold.append(dict(id=ident,answer=answer,letter='ABC'[pos],expected=facts))
    rng.shuffle(items)
    assert len({q['id'] for q in items})==len({q['record'] for q in items})==36
    for path in (OUT.parent/'remediation-025/blind/questions.json',):
        assert not {q['record'] for q in read(path)} & {q['record'] for q in items}
    key=token_bytes(32);nonce=token_bytes(12)
    data=wire(dict(salt=token_hex(32),rows=sorted(gold,key=lambda r:r['id'])))
    write(PANEL/'questions.json',wire(items));write(PANEL/'oracle.bin',nonce+AESGCM(key).encrypt(nonce,data,AAD))
    KEY.parent.mkdir(parents=True,exist_ok=True);write(KEY,win32crypt.CryptProtectData(key,'EAIEF independent rates 026',None,None,None,0))
    rule=dict(primary_facts='27 complete tables: all six rational outputs must agree exactly with independent calculations. Nine insufficient, conflicting or malformed tables must remain unresolved with no asserted numeric result. Check source identity and no delivery after withdrawal; reject hard threshold claims on any mismatch.',
              secondary_selection='025 structured selection vs 026 grounded selection on identical scoped cases, options and local 0.5B weights. One call, 1024 total including reserved 2 output tokens, fixed seed 42, temperature 0. Count missing as incorrect. Separate direct factual correctness from native answer.',
              native_quality='Stratified paired case bootstrap: sample nine cases with replacement in each of four strata, 10000 draws, seed 9246, linear 2.5% and 97.5% quantiles. Positive lower bound, no stratum worse, complete pairs, zero sends after withdrawal and costs respected for a broad choice-improvement claim. Direct factual checks do not imply a business action.',
              disclosure='Both archive identities and all receiver, fact and ordinary withdrawal observations must be sealed and verified prior to decryption. No adaptive prediction retries.')
    write(file,wire(dict(registered_at=now(),builder=ref(Path(__file__).resolve()),public=ref(PANEL/'questions.json'),
                         sealed_gold=ref(PANEL/'oracle.bin'),plaintext_sha256=sha256(data).hexdigest(),rule=rule,
                         population=36,groups=GROUPS,n_per_group=9,prior_scope=ref(OUT.parent/'remediation-025/blind/commitment.json'))))
    return ref(file)


if __name__=='__main__': print(register())
