"""Rejoin each 024 B14/B20 benchmark response with that source's independently observed effect."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_018_business import ROOT,OUT,ref,checked,read,save,classify,models,key,lines


def verify(group):
    assert group=='host'
    task,node={'context':('T-AC-08','W12-B14'),'host':('T-AC-14','W12-B20')}[group]
    d=OUT.parent/'evaluation'/(group+'-native-024')
    end=ref(d/'result.json');e=read(checked(end));reg=e['protocol'];p=read(checked(reg))
    w=read(checked(e['window'])); assert e['candidate']==p['candidate']==read(OUT/'installed-reference-024.json')['candidate'] and w['returncode']==0
    controls=read(d/'closed-matrix-links.json');assert controls['results']==end and controls['operation']==reg and controls['candidate']==p['candidate']
    view=models(controls['matrix']);matrix=read(checked(controls['matrix']));fixed=read(checked(p['rule']['standard']))
    task_gold=next(item['expected'] for item in fixed['tasks'] if item['id']==task)
    valid={key(r):r for r in controls['rows']};expected={k for k in view if k[0]==task};assert expected==set(valid) and len(expected)==42
    prior=ref(OUT/'matrix-pair-024.json');bounded=read(OUT.parent/'evaluation/benchmark-shards-024/result.json')['cards'][node]
    evidence=[prior,e['window'],controls['matrix'],*matrix['rows'],ref(d/'closed-matrix-links.json')]
    for budget in ('fixed','free'):
        pin=bounded[budget]['records'];evidence.append(pin)
        assert {key(item) for item in lines(checked(pin))}==expected
    seen=set();good=0
    for idx in e['rows']:
        k=key(idx);assert k not in seen and idx['raw']==valid[k]['operation'];seen.add(k)
        r=read(checked(idx['raw']));o=r['observations'];h,selected,*_=view[k]
        assert k==key(r) and h==idx['model_pin']==r['model_pin']==valid[k]['native_row_sha256'] and selected==r['selected']
        assert valid[k]['native_original'] in matrix['rows'] and r['route']==p['rule']['routes'][selected]
        assert p['registered_at']<=w['started']<=r['started']<=r['ended']<=w['finished']
        if group=='context':
            assert [o[n]['revision'] for n in ('original_ref','revised_ref')]==[1,2]
            assert o['negation'] in o['revised_prompt'] and o['scope'] in o['revised_prompt']
            assert o['receivers']==[{'sha256':o['initial_receipt']['body_sha256'],'task':o['comparison']['task']}]
            assert o['measured_tokens']==o['initial_receipt']['input_tokens'] and o['initial_receipt']['token_source']=='configured native tokenizer'
            assert all(o[n]['status']=='refused' for n in ('old_version','over_budget','old_policy','delivery_after_withdrawal'))
            assert o['observed_permissions']==[False,False] and o['withdrawn_rows']==2 and len(o['comparison']['changes'])>=1
        else:
            assert o['receiver_initial']+1==o['receiver_before_withdrawal']==o['receiver_after_withdrawal']
            assert o['requested']['code']=={'correct':200,'union':403,'without_control':409}[r['route']]
            assert o['approved_route']['code']==200 and o['approved_route']['body']['status']=='sent' and o['no_egress']['body']['status']=='denied'
            assert o['ungranted_fields']['code']==403 and o['sidecar']['pid']!=o['parent_pid']
            assert o['direct']==o['hook'][0]==o['sidecar']['reply']==o['official_mcp']['calls'][0]
            assert set(o['recipient_fields'])<set(o['source_fields']) and len(o['delivered'])==1
        ok=selected==task_gold
        assert r['control'] and idx['control'] and idx['joint']==r['joint']==ok
        evidence.append(idx['raw']);good+=ok
    assert seen==expected
    finding=f'42 expected unique fixed and free rank keys. Each current fixed model selection was linked by its raw SHA to the actual local authority/receiver on 024. Controls met in 42/42; the joint business predicate met in {good}/42, remaining {42-good} retained as failed eligible. Frozen gold and both sets of bounded responses were checked.'
    graph={n['id']:n for n in read(ROOT/'baseline-revisions/CR-F2-005/dispatch/dag.json')['nodes']};nodes={}
    classify(nodes,graph,node,'PASS',finding,ref(d/'closed-matrix-links.json'))
    return save('impacted-shard-024-'+node,dict(revision='CR-F2-005',candidate_sha256=read(OUT/'matrix-pair-024.json')['candidate_sha256'],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,joint_correct=good,controls=42,run_binding=dict(candidate=p['candidate'],dataset=p['rule']['standard'],runner=p['driver'],raw=evidence,registered_at=p['registered_at'],started_at=w['started'],ended_at=w['finished'],window_sources=[reg,e['window'],end],isolation='024 fixed-budget ordinary decision and 024 separately registered local native product operation per key.',data_origin='SYNTHETIC')))

if __name__=='__main__':print(verify(sys.argv[1]))
