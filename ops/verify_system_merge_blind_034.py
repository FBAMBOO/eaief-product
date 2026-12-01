"""Check whole-source round trips, native byte identity, boundary delivery and independent blind answers."""
from collections import Counter
from contextlib import closing
from hashlib import file_digest
import json
from pathlib import Path
import re
import sqlite3
import sys
from types import ModuleType
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_system_retrieval_blind_031 as grader
from verify_system_retrieval_gate_034 import inspect
from verify_system_literal_gate_030 import MODEL,literal_ids,native_tokens,native,vocabulary
from verify_system_merge_seal_034 import BASE,PANEL,KEY,AAD
from verify_system_policy_seal import wire
from verify_system_reuse import checked,digest,read,ref
from verify_system_root_causes_025 import immutable


def solve(q,source,opts):
    case=re.search(r'batch-[a-f0-9]{10}',q)[0];cabinet=None
    if source.startswith('Entry export\n'):
        obj,_=json.JSONDecoder().raw_decode(source[len('Entry export\n'):]);assert obj['signature']['case']==case
        cabinet=obj['signature']['cabinet']
    else:
        m=re.search('Signed cabinet for '+case+r' = (\w+)\.',source)
        if m:cabinet=m[1]
    answer='File in the '+cabinet+' cabinet.' if cabinet else 'Obtain the signed cabinet entry.'
    assert answer in opts
    return answer


def verify():
    run=BASE/'blind-native';seal=ref(run/'end.json');end=read(checked(seal));reg=read(checked(end['registration']))
    c=read(checked(reg['commitment']));assert c['registered_at']<=reg['registered_at'] and c['public']==reg['public']
    assert c['semantic_parent']==reg['candidates']['033'] and reg['profile']=={'033':'legacy','034':'choice-1024-2'}
    for k in ('runner','adapter','native_worker'):checked(reg[k])
    questions={q['id']:q for q in read(checked(reg['public']))};assert len(questions)==12
    with closing(sqlite3.connect(checked(reg['source']).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        assert dict(db.execute('select id,body from records'))=={i:q['record'] for i,q in questions.items()}
    with MODEL.open('rb') as f:assert file_digest(f,'sha256').hexdigest()==reg['weights']==c['model_sha256']
    vocab=vocabulary(MODEL);versions=('033','034');points={};costs={};raw={};observed={}
    saved=grader.native_tokens,grader.inspect_prompt,grader.solve
    try:
        for v in versions:
            grader.inspect_prompt=inspect;grader.native_tokens=literal_ids if v=='034' else native_tokens
            points[v],costs[v]=grader.audit_raw(run,v,reg,end,questions,144);raw[v]={};observed[v]={}
            for f in read(checked(end['versions'][v]))['raw']:
                with closing(sqlite3.connect(checked(f).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
                    for i,m,a,s,b,h in db.execute('select id,mode,arm,seed,raw,sha256 from cells'):
                        key=i,m,a,s;assert points[v][key]['raw']==h==digest(b)
                        row=json.loads(b);raw[v][key]=row
                        observed[v][key]=native('literal' if v=='034' else '030',row,vocab)
        gold,released=grader.reopen_gold(PANEL,KEY,AAD,reg,seal);grader.solve=solve
        assert set(gold)==set(questions)
        scores,contrasts,details=grader.summarize(versions,questions,gold,points)
    finally:grader.native_tokens,grader.inspect_prompt,grader.solve=saved
    with ZipFile(checked(reg['candidates']['034'])) as z:
        pkg=ModuleType('sealed_merge_034');pkg.__path__=[]
        framed=ModuleType('sealed_merge_034.framed_choice')
        sys.modules[pkg.__name__]=pkg;sys.modules[framed.__name__]=framed
        try:
            exec(compile(z.read('src/eaief/context/framed_choice.py'),'<sealed-fallback-layout>','exec'),vars(framed))
            mod=dict(__name__='sealed_merge_034.choices',__package__=pkg.__name__)
            exec(compile(z.read('src/eaief/context/choices.py'),'<pinned-layout-generator>','exec'),mod)
        finally:
            del sys.modules[framed.__name__],sys.modules[pkg.__name__]
    counts=Counter();by_stratum={};rows=[]
    for key,reference in raw['033'].items():
        i,m,a,s=key;row=raw['034'][key];q=questions[i];g=gold[i];o=observed['034'][key]
        assert all(row[k]==reference[k] for k in ('documents','options','grant','statements'))
        assert o['exact'];data=dict(id=i,mode=m,arm=a,seed=s,source_format=g['domain'],wire={v:observed[v][key] for v in versions})
        if m=='free' and a=='D_full':
            attrs={k:row['documents'][0][k] for k in ('kind','known','root','scope','text','unit','valid_from','valid_until')}
            args=q['question'],[wire(attrs).decode()],row['options']
            first=mod['choice_prompt'](*args);length=len(literal_ids(first));target=g['free_first_layout_literal_tokens']
            assert length==target
            # Re-select through the package and independently audit every selected output above.
            selected,projection=mod['fit_choice_prompt'](*args,literal_ids,1022)
            assert selected==row['prompt'];entry=by_stratum.setdefault(str(target),Counter())
            sent=o['sent'];truncated=bool(sent and row['delivery']['response']['truncated'])
            min_found=min(n for k,n in projection.items() if k.endswith('tokens') and isinstance(n,int))
            expected=(min_found<=1022);counts.update(admission_errors=int(expected!=sent))
            entry.update(n=1,sent=int(sent),untruncated=int(sent and not truncated),truly_over=int(not expected),exact=int(o['exact']))
            data.update(first_layout_tokens=length,searched_tokens=projection,expected_sent=expected,truncated=truncated)
        counts.update(n=1,source_equal=1,exact_utf8=int(o['exact']),sent=int(o['sent']),
                      sent_truncated=int(bool(o['sent'] and row['delivery']['response']['truncated'])))
        rows.append(data)
    return immutable(BASE/'review/blind-fresh.json',dict(program=ref(Path(__file__).resolve()),independent_parser=ref(Path(__file__).with_name('verify_system_retrieval_gate_034.py')),
        native_byte_verifier=ref(Path(__file__).with_name('verify_system_literal_gate_030.py')),registration=end['registration'],sealed=seal,
        oracle_release=released,candidates=reg['candidates'],model_sha256=reg['weights'],results=scores,comparisons=contrasts,costs=costs,items=details,
        counts=counts,free_full_by_first_layout=by_stratum,wire_observations=rows,engineering_pass=counts['exact_utf8']==144 and counts['admission_errors']==counts['sent_truncated']==0,
        scope='Four synthetic source-format family clusters; report transfer separately from the signed 24-task business gate.'))


if __name__=='__main__':print(verify())
