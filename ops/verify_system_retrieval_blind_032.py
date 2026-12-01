"""Verify the new holdout and old-panel regression from source rows, token IDs and sealed model answers."""
from collections import Counter
from contextlib import closing
from hashlib import file_digest
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_system_retrieval_blind_031 as old
from verify_system_retrieval_gate_032 import inspect
from verify_system_retrieval_seal_032 import BASE,PANEL,KEY,AAD,OLDER
from verify_system_policy_seal import wire
from verify_system_reuse import OUT,checked,read,ref,digest
from verify_system_root_causes_025 import immutable


def audit(run,v,questions):
    end=read(run/'end.json');reg=read(checked(end['registration']));commit=read(checked(reg['commitment']))
    assert commit['public']==reg['public'] and commit['registered_at']<=reg['registered_at'] and len(questions)==18
    checked(reg['runner'])
    with closing(sqlite3.connect(checked(reg['source']).as_uri()+'?mode=ro',uri=True)) as db:
        assert dict(db.execute('select id,body from records'))=={k:q['record'] for k,q in questions.items()}
    with old.MODEL.open('rb') as f:assert file_digest(f,'sha256').hexdigest()==reg['weights']
    original=old.inspect_prompt
    old.inspect_prompt=inspect
    try:return old.audit_raw(run,v,reg,end,questions)
    finally:old.inspect_prompt=original


def native_boundaries(questions,gold,reg,versions,rows):
    with ZipFile(checked(read(PANEL/'commitment.json')['legacy'])) as z:
        old_module={};exec(compile(z.read('src/eaief/context/choices.py'),'<prior-budget-renderer>','exec'),old_module)
    with ZipFile(checked(reg['candidates']['032'])) as z:
        current_module={};exec(compile(z.read('src/eaief/context/choices.py'),'<current-budget-renderer>','exec'),current_module)
    counts=Counter();out=[]
    for ident,g in gold.items():
        promised=g.get('free_legacy_compact')
        if promised is None:continue
        q=questions[ident]
        doc=dict(kind='value',known=1,root='snapshot/'+ident,scope=ident,unit='record',valid_from=1,valid_until=40,text=q['record'])
        record=[wire(doc).decode()]
        for j,opts in enumerate(q['orders'],42):
            params=(q['question'],record,opts)
            legacy_compact=len(old.native_tokens(old_module['choice_prompt'](*params,compact=True)))
            assert legacy_compact==promised
            sizes={expanded+'_'+layout:len(old.native_tokens(current_module['choice_prompt'](*params,expand=(expanded=='expanded'),compact=(layout=='compact'))))
                   for expanded in ('json','expanded') for layout in ('full','compact')}
            assert sizes['json_compact']==legacy_compact
            admissible=min(sizes.values())<=1022
            # All authorized receipts require an A/B/C completion, including any truncated completion.
            by_version={v:rows[v][ident,'free','D_full',j]['sent'] for v in versions}
            counts.update(rows=1,legacy_admitted=int(promised<=1022),current_admissible=int(admissible),
                       current_sent=int(by_version['032']),rescued=int(by_version['032'] and not by_version['031']),
                       newly_refused=int(not by_version['032'] and by_version['031']),
                       admission_errors=int(bool(by_version['032'])!=admissible))
            out.append(dict(id=ident,seed=j,sizes=sizes,sent=by_version))
    assert counts['rows']==27
    return dict(counts=counts,pass_admission=counts['admission_errors']==0,records=out)


def deliveries(run,v):
    end=read(run/'end.json');sealed=read(checked(end['versions'][v]));rows={}
    for link in sealed['raw']:
        with closing(sqlite3.connect(checked(link).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            for ident,m,a,s,data,h in db.execute('select id,mode,arm,seed,raw,sha256 from cells'):
                assert digest(data)==h
                obs=json.loads(data);rows[ident,m,a,s]=dict(sent=obs['delivery'] is not None)
    return rows


def verify(panel):
    assert panel in ('fresh','regression')
    run=BASE/('blind-native-'+panel);seal=ref(run/'end.json');end=read(checked(seal));reg=read(checked(end['registration']))
    design=read(checked(reg['design']));assert design['registered_at']<=reg['registered_at'] and checked(reg['native_runner']).is_file()
    questions={q['id']:q for q in read(checked(reg['public']))};data={};costs={};native={};versions=('031','032')
    runs=dict.fromkeys(versions,run)
    if panel=='regression':runs['031']=OUT.parent/'remediation-031/blind-native-retry'
    for v in versions:
        data[v],costs[v]=audit(runs[v],v,questions)
        native[v]=deliveries(runs[v],v)
    if panel=='fresh':
        gold,released=old.reopen_gold(PANEL,KEY,AAD,reg,seal)
    else:
        released=ref(OLDER/'release.json');p=read(checked(released));assert p['commitment']==reg['commitment']==design['previous_panel']
        prior=read(checked(p['opened']));assert p['opened']['sha256']==read(checked(p['commitment']))['plaintext_sha256']
        gold={g['id']:g for g in prior['items']}
    assert set(gold)==set(questions)
    stats,comparisons,details=old.summarize(versions,questions,gold,data)
    control={'fresh_native_boundaries':native_boundaries(questions,gold,reg,versions,native)} if panel=='fresh' else {}
    return immutable(BASE/f'review/blind-{panel}.json',dict(program=ref(Path(__file__).resolve()),grader=ref(Path(old.__file__)),
        prompt_decoder=ref(Path(__file__).with_name('verify_system_retrieval_gate_032.py')),candidates={v:read(checked(read(runs[v]/'end.json')['registration']))['candidates'][v] for v in versions},
        seals={v:ref(runs[v]/'end.json') for v in versions},registration=end['registration'],oracle_release=released,design=reg['design'],
        results=stats,comparisons=comparisons,costs=costs,items=details,**control))


if __name__=='__main__':print(verify(sys.argv[1]))
