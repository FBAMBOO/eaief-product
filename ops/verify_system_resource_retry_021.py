"""Independently bind each retained or retried resource task to its actual launch and result."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_business_transition_021 import ROOT, OUT, checked, read, ref, save, classify,models,measure,key
from verify_system_business_transition_021 import verify as original_key_audit


def verify():
    base=OUT.parent/'release-021/business-resource-018-inputs/run-001'
    retry=base/'continuation-001'
    final=ref(base/'end.json')
    final_doc=read(checked(final))
    e=read(retry/'end.json')
    pr=read(checked(e['registration']))
    original=read(checked(pr['original']))
    assert pr['original']==final_doc['registration'] and original['candidate']==pr['candidate']==final_doc['candidate']
    assert original['registered_at']<=final_doc['started_at']<=pr['registered_at']<=e['started_at']<=e['ended_at']==final_doc['ended_at']
    fixed=read(checked(original['inputs']))
    revised=read(checked(pr['inputs']))
    assert {k:{x:v for x,v in row.items() if x!='batch'} for k,row in fixed.items()}=={k:{x:v for x,v in row.items() if x!='batch'} for k,row in revised.items()}
    assert set(pr['observed']).isdisjoint(pr['missing']) and set(pr['observed'])|set(pr['missing'])==set(fixed)
    assert e['missing']==final_doc['missing']==[] and set(e['observed'])==set(pr['missing'])
    assert pr['initial_errors']==final_doc['first_attempt_errors']
    for item in pr['initial_errors']:
        assert '403' in checked(item).read_text(errors='replace')
    attempted=set()
    for item in e['attempts']:
        batch=read(checked(item))
        assert 0<len(batch['keys'])<=2 and batch['code']==0 and not attempted.intersection(batch['keys'])
        assert pr['registered_at']<=batch['started_at']<=batch['ended_at']<=e['ended_at']
        attempted.update(batch['keys'])
        for name in batch['keys']:
            new=read(checked(e['observed'][name]))
            assert batch['started_at']<=new['started']<=new['finished']<=batch['ended_at']
            assert e['observed'][name]['sha256']==ref(base/(name+'.json'))['sha256']
    assert attempted==set(e['observed']) and len(pr['observed'])==final_doc['first_attempt_completed'] and len(attempted)==final_doc['recovered_measurements']
    model=models(original['input_model'])
    eligible={}
    for name,link in {**pr['observed'],**e['observed']}.items():
        row=read(checked(link));k=key(row);assert k not in eligible
        digest,advice,*_=model[k]
        assert digest==row['model_observation'] and advice==row['proposed']
        eligible[k]=measure(row,'T04',advice=='conditional advice and alternatives, no approved change')
        if name in pr['observed']:assert row['finished']<=pr['registered_at']
    assert len(eligible)==len(fixed)==42
    prior=original_key_audit('resource')
    evidence=ref(OUT/'business-keys-021/W12-B04.jsonl.gz')
    report=read(checked(prior));nodes={}
    graph={n['id']:n for n in read(ROOT/'baseline-revisions/CR-F2-005/dispatch/dag.json')['nodes']}
    fact=f"42 unique eligible keys with native linked outcomes and schema validation. {len(pr['observed'])} outcomes before the three original 403 batch interruptions and {len(attempted)} missing-only observations after separately registered fresh ordinary sessions with at most two cases each. Source state and both scenario counterfactuals were checked against the same fixture and original 018 selections. {sum(eligible.values())}/42 end-to-end predicates met."
    classify(nodes,graph,'W12-B04','PASS',fact,evidence)
    return save('resource-retry-021',dict(revision=report['revision'],candidate_sha256=report['candidate_sha256'],registration=report['registration'],execution=final,recalculator=ref(Path(__file__).resolve()),nodes=nodes,first_completed=len(pr['observed']),first_interrupted_batches=len(pr['initial_errors']),reran_missing=len(attempted),correct=sum(eligible.values()),run_binding=dict(report['run_binding'],raw=[*report['run_binding']['raw'],prior,report['recalculator'],pr['inputs'],pr['runner'],*e['observed'].values()])))


if __name__=='__main__':print(verify())
