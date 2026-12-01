"""Check 041 native receipts, the original gate, and an independently solved mixed-format transfer panel."""
from collections import Counter,defaultdict
from contextlib import closing
from functools import lru_cache
from hashlib import file_digest,sha256
import json
from pathlib import Path
import re
from random import Random
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import native_line_index_041 as subject
import verify_retrieval_transfer_037 as transfer
from seal_line_index_transfer_041 import AAD,KEY,PANEL
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import decode,vocabulary
from verify_system_policy_seal import wire
from verify_system_retrieval_gate_031 import load,score
from verify_system_retrieval_gate_036 import inspect
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=subject.BASE;ORIGINAL=BASE/'original';BLIND=BASE/'blind';FIELDS=('kind','text','unit','scope','root','valid_from','valid_until','known')
MARK='Source row index (literal co-occurrence only): '


@lru_cache(maxsize=1)
def model():
    plan=read(BASE/'native/protocol.json');anchor=read(checked(plan['package_profile']));weights=Path(read(checked(anchor['source']))['cached'])
    with weights.open('rb') as f:assert file_digest(f,'sha256').hexdigest()==anchor['assets']['weights']
    return weights


@lru_cache(maxsize=800)
def ids(prompt):
    return json.loads(subprocess.run([TOKENIZER,'-m',model(),'--stdin','--ids','--no-bos','--no-escape'],input=prompt.encode(),capture_output=True,check=True).stdout)


def parse(version,prompt,doc,q,opts):
    base=prompt;prefix,sep,tail=prompt.rpartition('\nOptions:\n')
    if sep and ('\n'+MARK) in prefix:
        before,section=prefix.rsplit('\n'+MARK,1);annotation=MARK+section;assert version=='041';base=before+sep+tail
    else:annotation=''
    layout=inspect('036',base,doc,q,opts)
    if version=='041':
        index=subject.module('line_index_041',subject.INDEX)['index_records'](q,[wire({k:doc[k] for k in FIELDS}).decode()])
        left,split,right=base.rpartition('\nOptions:\n');possible=left+'\n'+index+split+right
        assert annotation==(index if index and split and len(ids(possible))<=1022 else '')
        if annotation:
            for entry in json.loads(annotation[len(MARK):]):
                assert entry['document']==1 and entry['label'].casefold() in q.casefold()
                assert all(1<=i<=len(doc['text'].splitlines()) and doc['text'].splitlines()[i-1].lstrip().startswith(entry['label']) for i in entry['matched_lines'])
    return layout


def business(q,source,opts):
    first,a,second,b,label=re.search(r'desk is processing (\w+) (W-[A-F0-9]+) and (\w+) (X-[A-F0-9]+)\. Use the (.*?) for this combination\.',q).groups()
    field=re.search(r'When its (\w+) is',q)[1];yes,allow,no,hold,unknown=re.findall(r"'([^']+)'",q);assert {allow,hold,unknown}==set(opts)
    qualified=[]
    for row in source.splitlines():
        if not row.startswith(label):continue
        payload=row[len(label):]
        if payload.startswith(' {'):
            x=json.loads(payload);v=x.get('job',x);actual_first,actual_second=v[first],v[second];decision=x.get('measurement',x)[field]
        elif payload.startswith(' | '):
            fields=dict(s.split('=',1) for s in payload[3:].split(' | '));actual_first,actual_second,decision=fields[first],fields[second],fields[field]
        elif payload.startswith((',', '\t')): actual_first,actual_second,decision=payload[1:].split(payload[0])
        else:
            actual_first,actual_second,decision=re.fullmatch(r': the '+first+r' tagged (\S+) completed '+second+r' (\S+); '+field+r' was (.*?)\.',payload).groups()
        if (actual_first,actual_second)==(a,b):qualified.append(decision)
    assert len(qualified)<=1
    return {yes:allow,no:hold}[qualified[0]] if qualified else unknown


def receipts(track,version,logical):
    seen=Counter();origins=Counter();fresh=Counter();links=[]
    prior=BASE/'native'/('original-prior.sqlite' if track=='original' else 'blind-prior.sqlite')
    cache=sqlite3.connect(prior.as_uri()+'?mode=ro&immutable=1',uri=True) if prior.exists() else None
    try:
        for path in sorted((BASE/'native'/track).glob(f'{track}-{version}-*.sqlite')):
            links.append(ref(path));mode=path.stem.split('-')[-2] if track=='original' else 'blind'
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
                assert db.execute('pragma integrity_check').fetchone()==('ok',)
                for h,raw,response,origin,src,beg,fin in db.execute('select h,body,response,origin,source,started,finished from calls'):
                    assert sha256(raw).hexdigest()==h and beg<=fin;ans=json.loads(response);body=json.loads(raw)
                    assert ans['stop_type']=='eos' and not ans['truncated'] and Path(ans['model']).samefile(model()) and body['n_predict']==2
                    assert body['prompt']==ids(ans['prompt']) and len(body['prompt'])+2<=1024
                    old=cache.execute('select body,response,source,force from prior where mode=? and h=?',(mode,h)).fetchone() if cache and (track=='original' or version=='041') else None
                    if origin=='existing_exact':assert old and (raw,response,src)==old[:3] and not old[3]
                    else:
                        assert origin=='fresh_native' and (not old or old[3]);fresh[mode]+=1
                        if old:assert src==old[2] and ans['content']==json.loads(old[1])['content']
                    origins[origin]+=1;seen[h,sha256(response).hexdigest()]+=1
    finally:
        if cache:cache.close()
    assert seen==logical and sum(seen.values())==288
    if track=='original':assert all(fresh[mode]>=4 for mode in ('fixed','free'))
    if track=='blind' and version=='036':assert origins=={'fresh_native':288}
    return dict(origins=origins,fresh_by_mode=fresh,records=links)


def paired(v):
    n=len(v);width=3 if n==24 else 12;den=n*width;rng=Random(9246);draws=sorted(sum(rng.choices(v,k=n)) for _ in range(10000));lo,hi=draws[249],draws[9749]
    return dict(delta_count=sum(v),lower_count=lo,upper_count=hi,denominator=den,delta=sum(v)/den,ci95=[lo/den,hi/den],noninferior=100*lo>=-5*den)


def original():
    end=read(ORIGINAL/'end.json');reg=read(checked(end['registration']));plan=read(checked(reg['projection_protocol']));oldend=read(checked(plan['old_native']));oldgrade=read(checked(plan['old_review']))
    assert plan['reviewer']==ref(Path(__file__).resolve()) and plan['candidate']==end['candidate']==oldend['candidate'] and plan['package_profile']==oldgrade['descriptor']
    assert plan['index']['sha256']==subject.INDEX and plan['projection']['sha256']==subject.PROJECTION
    meta=read(checked(reg['public_metadata']));vocab=vocabulary(model());logical=Counter();regimes={};details=[]
    for mode in ('fixed','free'):
        p=read(checked(reg['sources'][mode]['parent']));gold=read(checked(p['preexisting_key'])); official={x['id']:x['expected'] for x in read(checked(p['standard']))['tasks']}
        assert p['cost_ceiling']==dict(input_plus_output_tokens=1024,output_tokens=2,external_usd=0)
        assert [x['sha256'] for x in end['regimes'][mode]['sources']]==[x['sha256'] for x in oldend['regimes'][mode]['sources']]
        parents=load(oldend['regimes'][mode]['rows']);current=load(end['regimes'][mode]['rows']);assert parents.keys()==current.keys() and len(current)==144
        table={};oldpts={};stats=Counter();sel=Counter()
        for k,(h,r,begin,fin) in sorted(current.items()):
            t,a,s=k;oldsha,old,_,_=parents[k];q=meta[t]['prompt']+' Choose the outcome consistent with this request and the scoped records.'
            assert reg['registered_at']<=begin<=fin<=end['finished'] and all(r[x]==old[x] for x in ('options','evidence','operations','source_pins','source_length'))
            [doc]=r['evidence'];parse('041',r['prompt'],doc,q,r['options']);assert parse('036',old['prompt'],doc,q,r['options'])
            oldbody=old['receipt']['body'];body=r['receipt']['body'];response=r['delivery']['response'];equal=body==oldbody
            assert dict(body,prompt=None)==dict(oldbody,prompt=None) and body['prompt']==ids(r['prompt']) and decode(body['prompt'],vocab)==r['prompt'].encode()
            assert equal==(r['prompt']==old['prompt']) and (equal or MARK in r['prompt']); assert a!='baseline' or equal
            expected=gold[t][str(s)];assert r['options']['ABC'.index(expected)]==official[t];letter,ok,*_=score(r,k,expected);_,before,*_=score(old,k,expected)
            if equal:assert ok==before
            table[k]=int(ok);oldpts[k]=int(before);sel[a]+=int(ok);stats['same_request' if equal else 'indexed']+=1
            logical[r['receipt']['sha256'],sha256(wire(response)).hexdigest()]+=1
            details.append(dict(mode=mode,task=t,arm=a,seed=s,receipt=h,prior=oldsha,indexed=not equal,expected=expected,actual=letter,correct=bool(ok)))
        qids=sorted(meta);keydiff=[sum(table[t,'D_full',s]-table[t,'baseline',s] for s in (42,43,44)) for t in qids]
        uplift=[sum(table[t,'D_full',s]-oldpts[t,'D_full',s] for s in (42,43,44)) for t in qids]
        outcomes=Counter(('both' if table[t,'D_full',s] and table[t,'baseline',s] else 'gained' if table[t,'D_full',s] else 'lost' if table[t,'baseline',s] else 'neither') for t in qids for s in (42,43,44))
        regimes[mode]=dict(scores=sel,paired=outcomes,original_gate=paired(keydiff),change_vs_036=paired(uplift),wire=stats)
    operating=receipts('original','041',logical)
    return immutable(ORIGINAL/'independent-review.json',dict(program=ref(Path(__file__).resolve()),sealed=ref(ORIGINAL/'end.json'),subject=reg['projection_protocol'],
        regimes=regimes,keys=details,receiver=operating,all_noninferior=all(x['original_gate']['noninferior'] for x in regimes.values())))


def blind():
    plan=read(BASE/'native/protocol.json');assert plan['reviewer']==ref(Path(__file__).resolve());native={}
    for v in ('036','041'):
        end=read(BLIND/('blind-native-'+v)/'end.json');reg=read(checked(end['registration']));assert reg['projection_protocol']==ref(BASE/'native/protocol.json')
        bundle=read(checked(end['versions'][v]));logical=Counter()
        for rawref in bundle['raw']:
            with closing(sqlite3.connect(checked(rawref).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
                for raw,h in db.execute('select raw,sha256 from cells'):
                    assert sha256(raw).hexdigest()==h;r=json.loads(raw);logical[r['receipt']['sha256'],sha256(wire(r['delivery']['response'])).hexdigest()]+=1
        native[v]=receipts('blind',v,logical)
    transfer.location=lambda track:(PANEL,KEY,AAD);transfer.solve=business
    standard=transfer.audit('line-index-041',['036','041'],parse,Path(__file__).resolve()); report=read(checked(standard)); tally={}
    gold={r['id']:r for r in read(checked(read(checked(report['oracle_release']))['opened']))['items']}
    for mode in ('fixed','free'):
        counts=defaultdict(Counter);by={};entries=[r for r in report['items'] if r['mode']==mode];changes=Counter()
        for r in entries:
            k=r['id'],r['seed'],r['version'],r['arm'];by[k]=int(r['actual']==r['target']);g=gold[r['id']];counts[r['version']+'/'+r['arm']][g['state']]+=by[k]
        for ident in gold:
            for s in (42,43,44):
                a,b=by[ident,s,'041','D_full'],by[ident,s,'036','D_full'];changes['both' if a and b else 'gain' if a else 'loss' if b else 'neither']+=1
        comparisons={}
        kinds={'041_retrieval':(('041','D_full'),('041','baseline')),'036_retrieval':(('036','D_full'),('036','baseline')),'full_vs_prior':(('041','D_full'),('036','D_full'))}
        for k,(x,y) in kinds.items():
            groups=defaultdict(int)
            for ident,g in gold.items():groups[g['pair']]+=sum(by[ident,s,*x]-by[ident,s,*y] for s in (42,43,44))
            c=paired([groups[g] for g in sorted(groups)]);expected=report['comparisons'][mode]['contrasts'][k];assert all(abs(l-r)<1e-12 for l,r in zip(c['ci95'],expected['ci95'])) and c['noninferior']==expected['noninferior'];comparisons[k]=c
        tally[mode]=dict(by_state=counts,full_vs_prior_transitions=changes,integer_comparisons=comparisons)
    return immutable(BLIND/'independent-review.json',dict(program=ref(Path(__file__).resolve()),standard_score=standard,original=ref(ORIGINAL/'independent-review.json'),
        receiver=native,regimes=tally,all_noninferior=report['all_noninferior'],scope='Prospective diagnostic panel only. Frozen business keys opened after both native bundles were sealed.'))


if __name__=='__main__': print(original() if sys.argv[1:]==['original'] else blind())
