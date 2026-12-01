"""Independently compare original 025 rows, fresh native sends, package source pins and local withdrawal."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import OUT, ROOT, read, ref, checked
from verify_system_observed import connection


def encoded(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()


def archived(pin):
    mode,task,variant,seed=pin['key']
    file=checked(pin['raw'])
    for path in (ROOT/pin['original_worker'],checked(pin['parent_worker'])):
        # One source may still have an active WAL for unrelated free-budget keys.
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
            body,h=db.execute('select raw,sha256 from cells where task=? and variant=? and seed=?',(task,variant,seed)).fetchone()
        assert sha256(body).hexdigest()==h
        if path==ROOT/pin['original_worker']:
            assert body==file.read_bytes() and h==pin['raw']['sha256']
        else:
            assert h==pin['parent_row']==read(file)['parent_raw_sha256']
    baseline=read(checked(pin['parent_protocol']))
    assert baseline['regime']==mode
    product=read(checked(pin['original_protocol']))['candidate']
    assert product==ref(OUT.parent/'release-025/candidate/EAIEF-REF.zip')
    return read(file)


def review():
    directory=OUT.parent/'remediation-028/ordinary-choice/run-001'
    plan,run=read(directory/'protocol.json'),read(directory/'end.json')
    assert run['registration']==ref(directory/'protocol.json') and plan['registered_at']<=run['started']<=run['ended']
    for f in [plan['runner'],plan['prior_service'],*run['raw']]:
        checked(f)
    previous=read(checked(plan['prior_service']))
    assert previous['candidate']==plan['candidates']['028'] and previous['original_withdrawal']['new_arrivals']==0
    members=('src/eaief/context/choices.py','src/eaief/context/__init__.py','src/eaief/context/_package.py',
             'src/eaief/catalog/__init__.py','src/eaief/catalog/_temporal.py','src/eaief/gates/profiles/__init__.py')
    pins={}
    for version,source in plan['candidates'].items():
        with ZipFile(checked(source)) as bundle:
            inventory=json.loads(bundle.read('inventory.json'))
            pins[version]={p:sha256(bundle.read(p)).hexdigest() for p in members}
            assert all(inventory[k]==v for k,v in pins[version].items())
    changed={m for m in members if pins['025'][m]!=pins['028'][m]}
    assert changed=={'src/eaief/context/__init__.py','src/eaief/context/_package.py'}
    samples=[]
    for pin in plan['source_rows']:
        mode,task,variant,seed=pin['key']
        original=archived(pin)
        question=json.loads(original['prompt'].split('\nQuestion:\n')[1].split('\nOptions:\n')[0])
        packet_by_version={}
        runs={}
        for ver in ('025','028'):
            group=directory/ver/mode
            record=read(group/(variant+'.json'))
            assert record['key']==pin['key'] and record['version']==ver
            authority=record['authority']
            assert 'rate_comparison' not in authority and authority['allow'] is True
            assert authority['question']==record['question']==question
            assert authority['choice_options']==record['question_options']==original['options']
            assert authority['scope']==authority['task']==task+'.'+variant and authority['destination']=='SIM-local-model'
            assert record['prompt']==original['prompt'] and record['source']==original['evidence']
            assert record['reference']==original['context'] and record['withdrawn']==['Context subject, epoch or destination unavailable']*2
            assert record['arrivals_after_withdrawal']==0
            with connection(group/'contexts.sqlite') as db:
                assert db.execute('pragma integrity_check').fetchone()==('ok',)
                [(package,)]=db.execute('select package from contexts where tenant=? and actor=? and id=? and revision=?',
                         ('site_east','analyst',record['reference']['id'],record['reference']['revision'])).fetchall()
            package=json.loads(package)
            docs=record['source']
            assert package['information_refs']==[d['source_ref'] for d in docs]
            assert package['evidence_refs']==[d['evidence_ref'] for d in docs]
            assert [x['watermark'] for x in package['snapshot_vector']]==[d['source_snapshot'] for d in docs]
            packet_by_version[ver]={k:package[k] for k in ('tenant','subject_ref','scope','information_refs','evidence_refs',
                'pinned_refs','snapshot_vector','stage','policy_epoch','selection_log')}
            wire,receipt=record['receiver'],record['delivery']
            assert wire==original['receipt'] and wire['sha256']==sha256(encoded(wire['body'])).hexdigest()==receipt['body_sha256']
            assert receipt['input_tokens']==len(wire['body']['prompt'])==receipt['response']['tokens_evaluated']
            assert receipt['output_cap']==wire['body']['n_predict']==2
            assert wire['body']['seed']==seed and wire['body']['grammar']=='root ::= [ABC]'
            assert receipt['response']['tokens_predicted']==original['delivery']['response']['tokens_predicted']
            letter=receipt['response']['content']
            assert not receipt['response']['truncated'] and letter in ('A','B','C') and letter==original['delivery']['response']['content']
            runs[ver]=dict(authority=authority,letter=letter,input_tokens=receipt['input_tokens'],
                           output_tokens=receipt['response']['tokens_predicted'],verified_receipt=wire['sha256'])
        assert runs['025']==runs['028'] and packet_by_version['025']==packet_by_version['028']
        samples.append(dict(key=pin['key'],input=pin['raw'],source_characters=len(original['evidence'][0]['text']),
                            untrimmed_characters=original['source_length'],operations=original['operations'],
                            result={k:v for k,v in runs['028'].items() if k!='authority'},reopen_denied_after_withdrawal=True,
                            deliver_denied_after_withdrawal=True,extra_sends_after_withdrawal=0))
    lengths={(s['key'][0],s['key'][2]):s['source_characters'] for s in samples}
    assert lengths=={('fixed','baseline'):21,('free','baseline'):21,('fixed','D_no_compression'):640,('free','D_no_compression'):781}
    assert all(bool(s['operations'])==(s['key'][2]!='baseline') for s in samples) and len(samples)==4
    report=dict(candidates=plan['candidates'],inputs=run['registration'],execution=ref(directory/'end.json'),
        recalculator=ref(Path(__file__).resolve()),package_members=pins,changed=sorted(changed),earlier_normal_service=plan['prior_service'],
        samples=samples,fresh_total_native_calls=8,covered='Four paired input-regime keys, one task and one seed. Reusable behavior on this observed ordinary three-option path includes approved-source projection, options, identical native delivery, use accounting, reply, and zero post-withdrawal sends.',
        limits='Every other original 025 prediction stays on 025. The sample does not rerun a complete matrix, distinguish general model superiority or perform a per-key downstream business operation; it does not cover typed rate grants.')
    target=OUT.parent/'remediation-028/review/ordinary-choice-compatibility.json'
    if target.exists():
        assert read(target)==report
    else:
        with target.open('x',encoding='utf8') as dest:
            json.dump(report,dest,ensure_ascii=False,indent=2)
    print(ref(target),[(s['key'][0],s['key'][2],s['result']['input_tokens'],s['result']['letter']) for s in samples])


if __name__=='__main__':
    review()
