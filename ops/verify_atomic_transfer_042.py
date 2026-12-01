"""Independently resolve directed and undirected readings and the held-out 042 gates."""
from collections import Counter,defaultdict
from functools import lru_cache
import json
from pathlib import Path
from random import Random
import re
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_retrieval_transfer_037 as transfer
from seal_atomic_transfer_042 import AAD,BASE,KEY,PANEL
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_policy_seal import wire
from verify_system_retrieval_gate_036 import inspect
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def decide(q,text,options):
    label,one,two=re.search(r'find the (.+?) for components (P[\dA-F-]+) and (P[\dA-F-]+)\.',q).groups()
    a,yes,b,no,missing=re.findall(r"'([^']+)'",q);assert set(options)=={yes,no,missing}
    directional='first component feeds the second' in q;assert directional!=('listed in either order' in q)
    found=[]
    for line in text.splitlines():
        if not line.startswith(label):continue
        value=line[len(label):]
        if value.startswith((': {',' {')):
            v=json.loads(value[value.index('{'):]);components=(v['components'] if 'components' in v else v['assembly']['endpoints'] if 'assembly'in v else [v['origin'],v['destination']]);reading=v['reading']
        elif value.startswith('\t'): x,y,reading=value[1:].split('\t');components=[x,y]
        else:x,y,reading=re.fullmatch(r'\. From (\S+) toward (\S+) the technician recorded (.*?)\.',value).groups();components=[x,y]
        if components==[one,two] or (not directional and components==[two,one]):found.append(reading)
    assert len(found)<=1
    return {a:yes,b:no}[found[0]] if found else missing


def verify():
    design=read(BASE/'protocol.json');gate=read(BASE/'admission.json');assert gate['eligible'] and read(checked(gate['independent_development']))['eligible_for_fresh_blind'] is True
    assert design['scorer']==ref(Path(__file__).resolve());program=checked(design['candidate']);ns={'__name__':'checked_atomic_source'};exec(compile(program.read_bytes(),str(program),'exec'),ns)
    d=read(checked(design['descriptor']));model=Path(read(checked(d['source']))['cached'])
    @lru_cache(maxsize=600)
    def ids(prompt):
        return json.loads(subprocess.run([TOKENIZER,'-m',model,'--stdin','--ids','--no-bos','--no-escape'],input=prompt.encode(),capture_output=True,check=True).stdout)
    def inspector(version,prompt,doc,q,opts):
        if version=='036':return inspect('036',prompt,doc,q,opts)
        assert version=='042';candidate=ns['evidence_note'](q,[wire({k:doc[k] for k in ('kind','text','unit','scope','root','valid_from','valid_until','known')}).decode()]);head,sep,tail=prompt.rpartition('\nOptions:\n')
        if candidate and sep:
            if head.endswith('\n'+candidate):
                plain=head[:-len(candidate)-1]+sep+tail;assert len(ids(prompt))+2<=1024
            else:
                plain=prompt;assert len(ids(head+'\n'+candidate+sep+tail))+2>1024
        else:plain=prompt
        return inspect('036',plain,doc,q,opts)
    for version in ('036','042'):
        end=read(BASE/('blind-native-'+version)/'end.json');r=read(checked(end['registration']));assert r['protocol']==ref(BASE/'protocol.json') and r['admission']==ref(BASE/'admission.json')
    transfer.location=lambda track:(PANEL,KEY,AAD);transfer.solve=decide
    std=transfer.audit('atomic-transfer-042',['036','042'],inspector,Path(__file__).resolve());grade=read(checked(std))
    gold={x['id']:x for x in read(checked(read(checked(grade['oracle_release']))['opened']))['items']};cases=defaultdict(list)
    for ident,x in gold.items():cases[x['pair']].append(ident)
    assert len(cases)==6 and all({gold[i]['state'] for i in v}=={'positive','negative','wrong_pair','unverified'} for v in cases.values())
    regimes={}
    for mode in ('fixed','free'):
        pts={(r['id'],r['version'],r['arm'],r['seed']):r['actual']==r['target'] for r in grade['items'] if r['mode']==mode};assert len(pts)==288
        by_state=defaultdict(Counter);opposites={};numbers=[]
        for family,items in sorted(cases.items()):
            confirmed=[i for i in items if gold[i]['state'] in ('positive','negative')];assert len(confirmed)==2
            opposites[family]=sum(all(pts[i,'042','D_full',s] for i in confirmed) for s in (42,43,44))
            numbers.append(sum(int(pts[i,'042','D_full',s])-int(pts[i,'042','baseline',s]) for i in items for s in (42,43,44)))
            for i in items:
                for version,arm in [('036','D_full'),('042','D_full'),('042','baseline')]:
                    by_state[version+'/'+arm][gold[i]['state']]+=sum(pts[i,version,arm,s] for s in (42,43,44))
        rng=Random(9246);dist=sorted(sum(rng.choices(numbers,k=6)) for _ in range(10000));lo,hi=dist[249],dist[9749];expected=grade['comparisons'][mode]['contrasts']['042_retrieval']
        assert all(abs(x/72-y)<1e-12 for x,y in zip((lo,hi),expected['ci95'])) and expected['noninferior']==(100*lo>=-5*72)
        regimes[mode]=dict(lower_count=lo,upper_count=hi,denominator=72,paired=expected['paired'],noninferior=expected['noninferior'],same_rotation_correct_opposites=opposites,by_state=by_state,
            passed=expected['noninferior'] and all(v>0 for v in opposites.values()))
    return immutable(BASE/'independent-review.json',dict(program=ref(Path(__file__).resolve()),standard=std,admission=ref(BASE/'admission.json'),
        regimes=regimes,passed=all(x['passed'] for x in regimes.values()),scope='Independent new transfer only, after successful original and known-identity checks.'))


if __name__=='__main__':print(verify())
