"""Verify the literal wire control and independently solve the new four-format blind questions."""
from collections import Counter
from contextlib import closing
from hashlib import file_digest
import json
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_system_retrieval_blind_031 as old
from verify_system_literal_gate_030 import native,literal_ids,native_tokens,inspect_prompt,vocabulary,MODEL,VERSIONS
from verify_system_literal_seal_030 import BASE,PANEL,KEY,AAD
from verify_system_reuse import checked,digest,read,ref
from verify_system_root_causes_025 import immutable


def solve(q,text,opts):
    case=re.search('Q-[0-9A-F]{8}',q)[0];assigned=None
    if text.startswith('Reviewed routing export '):
        obj,_=json.JSONDecoder().raw_decode(text[len('Reviewed routing export '):])
        if obj['context']=={'id':case,'current':True}:assigned=obj['route']['desk']
    else:
        result=re.search('Current assignment '+case+r': (\w+) desk\.',text)
        if result:assigned=result[1]
    expected='Use the '+assigned+' service desk.' if assigned else 'Obtain the current desk assignment.'
    assert expected in opts
    return expected


def verify():
    run=BASE/'blind-native';seal=ref(run/'end.json');end=read(checked(seal));reg=read(checked(end['registration']))
    c=read(checked(reg['commitment']));assert c['registered_at']<=reg['registered_at'] and c['public']==reg['public'] and c['candidates']==reg['candidates']
    checked(reg['runner']);checked(reg['native_worker'])
    qs={q['id']:q for q in read(checked(reg['public']))};assert len(qs)==12
    with closing(sqlite3.connect(checked(reg['source']).as_uri()+'?mode=ro',uri=True)) as db:
        assert dict(db.execute('select id,body from records'))=={i:q['record'] for i,q in qs.items()}
    with MODEL.open('rb') as f:assert file_digest(f,'sha256').hexdigest()==reg['weights']
    data={};costs={};raw={};wire_checks={};vocab=vocabulary(MODEL)
    before=old.native_tokens,old.inspect_prompt,old.solve
    try:
        old.inspect_prompt=lambda _,*args:inspect_prompt('030',*args)
        for v in VERSIONS:
            old.native_tokens=(literal_ids if v=='literal' else native_tokens)
            data[v],costs[v]=old.audit_raw(run,v,reg,end,qs,144)
            raw[v]={};wire_checks[v]={}
            for f in read(checked(end['versions'][v]))['raw']:
                with closing(sqlite3.connect(checked(f).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
                    for i,m,a,s,b,h in db.execute('select id,mode,arm,seed,raw,sha256 from cells'):
                        key=i,m,a,s;assert data[v][key]['raw']==digest(b)==h
                        row=json.loads(b);raw[v][key]=row;wire_checks[v][key]=native(v,row,vocab)
        gold,released=old.reopen_gold(PANEL,KEY,AAD,reg,seal);old.solve=solve
        assert set(gold)==set(qs)
        scores,contrasts,details=old.summarize(VERSIONS,qs,gold,data)
    finally:old.native_tokens,old.inspect_prompt,old.solve=before
    by_shape={};full_rows=[]
    for key,a in raw['030'].items():
        ident,mode,arm,seed=key;b=raw['literal'][key]
        assert all(a[k]==b[k] for k in ('prompt','documents','statements','options','grant'))
        shape=gold[ident]['domain']
        for v in VERSIONS:
            w=wire_checks[v][key];count=by_shape.setdefault(v+'/'+mode+'/'+arm+'/'+shape,Counter())
            count.update(n=1,sent=int(w['sent']),exact=int(w['exact']),correct=int(data[v][key]['choice']==gold[ident]['target']))
        full_rows.append(dict(id=ident,mode=mode,arm=arm,seed=seed,format=shape,versions={v:wire_checks[v][key] for v in VERSIONS}))
    return immutable(BASE/'review/blind-fresh.json',dict(program=ref(Path(__file__).resolve()),gate_verifier=ref(Path(__file__).with_name('verify_system_literal_gate_030.py')),
        registration=end['registration'],sealed=seal,oracle_release=released,model_sha256=reg['weights'],results=scores,comparisons=contrasts,costs=costs,
        by_format=by_shape,items=details,wire_observations=full_rows,all_literal_bytes_exact=all(w['exact'] for w in wire_checks['literal'].values())))


if __name__=='__main__':print(verify())
