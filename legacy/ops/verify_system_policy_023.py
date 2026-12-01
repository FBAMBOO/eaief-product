"""Reopen typed policy decisions and the actual receiver's call stream on release 023."""
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT, checked, read, ref, save


def receiver(row):
    sends = row['sends']
    assert len(sends) == row['receiver_delta'] <= 1
    if not sends:
        if 'error' not in row:
            delivery = row['delivery']
            assert delivery['status'] == delivery['response']['status'] == 'clarification_required'
            assert delivery['destination_contacted'] is False and delivery['input_tokens'] == 0
        return None
    send, = sends
    body, delivery = send['body'], row['delivery']
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
    assert send['sha256'] == delivery['body_sha256'] == digest
    assert len(body['prompt']) == delivery['input_tokens'] <= 1024
    assert body['n_predict'] == delivery['output_cap'] == 2 and send['response'] == delivery['response']
    assert send['response']['content'].strip() in ('A','B','C','D')
    assert not send['response']['truncated'] and send['response']['tokens_predicted'] <= 2
    return send['response']['content'].strip()


def verify():
    folder = ROOT/'evidence/system-revision/005/evaluation/policy-resolution-023'
    end = ref(folder/'end.json')
    e = read(checked(end))
    reg = e['protocol']
    p = read(checked(reg))
    for k in ('candidate','contract','driver','corpus','historic'):
        checked(p[k])
    tests = {q['id']:q for q in p['tests']+read(checked(p['corpus']))}
    gold_file = folder.parent/'policy-holdout-002/answers.json'
    gold = {q['id']:q for q in read(gold_file)['rows']}
    report = {}
    rows = {}
    window = [reg, end]
    starts = []
    for raw in e['raw']:
        row = read(checked(raw))
        key = row['id']
        assert key not in rows and p['registered_at'] <= row['started'] <= row['ended'] <= e['finished']
        starts.append(row['started'])
        rows[key] = row
        window.append(raw)
        answer = receiver(row)
        if key == 'missing':
            assert row['error'] and not row['sends']
            continue
        if key == 'legacy':
            continue
        q = tests[key]
        assert q['question'] == row['question']
        candidates = [d for d in q['documents'] if d['topic']==q['topic'] and d['site'] in (q['site'],'*') and d['role'] in (q['role'],'*') and d['valid_from']<=q['as_of']<d['valid_to'] and d['known_at']<=q['as_of']]
        latest = [d for d in candidates if d['revision']==max(x['revision'] for x in candidates if x['id']==d['id'])]
        labels = [d for d in row['sources'] if d['kind']=='policy_clause']
        assert sorted(json.dumps(d,sort_keys=True) for d in latest) == sorted(json.dumps(json.loads(d['text']),sort_keys=True) for d in labels)
        assert all(d['approved'] and d['source_ref']['tenant'] == row['context']['tenant'] for d in labels)
        resolution = row['delivery']['policy_resolution']
        assert resolution == row['formal']['compression']['policy_resolution']
        assert resolution['applicable_refs'] == [d['source_ref'] for d in labels]
        if key in gold:
            report[key] = dict(status=resolution['status'], model_choice=answer, gold=gold[key]['letter'],
                               correct=answer==gold[key]['letter'] if answer else not latest and resolution['status']=='no_applicable_policy')
    assert set(rows)==set(tests)|{'legacy'} and len(rows)==21
    tie=rows['tie']
    l,r=[d['source_ref'] for d in tie['sources'] if d['kind']=='policy_clause']
    observed,=tie['conflicts']
    assert observed == tie['delivery']['policy_resolution']['conflicts'][0] and observed['status']=='open'
    assert observed['left_ref']==l and observed['right_ref']==r and l!=r
    assert tie['formal']['conflict_refs']==[{k:observed[k] if k!='kind' else 'conflict' for k in ('tenant','id','revision','kind')}]
    for name, keys, bodies, status in [('tie',1,2,'source_conflict'),('same-body',1,1,'advisory'),('cross-id',2,2,'advisory')]:
        docs=[json.loads(d['text']) for d in rows[name]['sources'] if d['kind']=='policy_clause']
        assert len({(d['id'],d['revision']) for d in docs})==keys and len({d['text'] for d in docs})==bodies
        assert len({d['source_ref']['id'] for d in rows[name]['sources'] if d['kind']=='policy_clause'})==2
        assert rows[name]['delivery']['policy_resolution']['status']==status
    controls=read(checked(e['controls']))
    for k in ('foreign_ref','stale_source_ref','revoked'):
        assert controls[k]['denied'] and controls[k]['reason'] and controls[k]['delta']==0
    for k in ('recovered','reauthorized','legacy_explicit'):
        assert receiver(controls[k])
    assert rows['legacy']['prompt'] == controls['legacy_explicit']['prompt']
    emitted=[d for d in report.values() if d['model_choice']]
    stats=dict(previously_revealed_cases=len(report),model_calls=len(emitted),model_correct=sum(d['correct'] for d in emitted),typed_no_rule=len(report)-len(emitted),joint_correct=sum(d['correct'] for d in report.values()))
    assert len(report)==12
    note=f"Same ID and revision with two different texts produced a typed, reopenable conflict referencing two actual sources, with zero calls. Duplicate equal texts remained eligible. No applicable rule produced a typed clarification without contacting the model. Different IDs with incompatible instructions for the same decision still caused one model contact. Regression on already revealed examples: {stats}."
    return save('policy-resolution-023',dict(revision='CR-F2-005',candidate_sha256=read(ROOT/'baseline-revisions/CR-F2-005/manifest.json')['candidate_sha256'],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes={'W12-T04':dict(status='PARTIAL',criteria={'typed policy results':note})},regression=report,summary=stats,run_binding=dict(candidate=p['candidate'],dataset=p['corpus'],runner=p['driver'],raw=[*e['raw'],e['controls'],ref(gold_file)],registered_at=p['registered_at'],started_at=min(starts),ended_at=e['finished'],window_sources=window,isolation='Ordinary product context, local authorized synthetic policy records and loopback model.',data_origin='SYNTHETIC')))


if __name__=='__main__':
    print(verify())
