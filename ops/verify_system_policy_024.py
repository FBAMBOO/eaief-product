"""Recalculate purpose-authorized decisions from pre-registered 024 test inputs and the receiver."""
from collections import defaultdict
from pathlib import Path
import json
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_policy_023 import receiver
from verify_system_reuse import ROOT, OUT, checked, read, ref, save


def verify():
    f=OUT.parent/'evaluation/policy-purpose-024'
    end=ref(f/'end.json')
    e=read(checked(end))
    reg=e['protocol']
    p=read(checked(reg))
    for k in ('candidate','contract','driver','prior_driver','text_cases','earlier_oracle'):
        checked(p[k])
    gold={q['id']:q for q in read(checked(p['earlier_oracle']))['rows']}
    questions={q['id']:q for q in read(checked(p['text_cases']))}
    by=defaultdict(dict)
    rows={}
    starts=[]
    for link in e['rows']:
        row=read(checked(link))
        purpose=row['formal']['scope']['purpose']
        key=row['id']
        assert (key,purpose) not in rows
        rows[key,purpose]=row
        assert row['gate']['binding']['purpose']==purpose and row['gate']['binding']['scope']==key
        assert p['registered_at']<=row['started']<=row['finished']<=e['finished']
        starts.append(row['started'])
        answer=receiver(dict(row,sends=row['native']))
        resolution=row['delivery']['policy_resolution']
        assert row['formal']['compression']['policy_resolution']==resolution
        labels=[x for x in row['sources'] if x['kind']=='policy_clause']
        assert all(d['approved'] and d['source_ref']['tenant']==row['context']['tenant'] for d in labels)
        assert [x['source_ref'] for x in labels]==resolution['applicable_refs']
        if key not in gold:
            continue
        q=questions[key]
        assert row['question']==q['question']
        applicable=[v for v in q['documents'] if v['site'] in ('*',q['site']) and v['role'] in ('*',q['role']) and v['topic']==q['topic'] and v['valid_from']<=q['as_of']<v['valid_to'] and v['known_at']<=q['as_of']]
        latest=[d for d in applicable if d['revision']==max(v['revision'] for v in applicable if v['id']==d['id'])]
        assert sorted(json.dumps(x,sort_keys=True) for x in latest)==sorted(json.dumps(json.loads(d['text']),sort_keys=True) for d in labels)
        correct=answer==gold[key]['letter'] if answer else q['options'][ord(gold[key]['letter'])-65].casefold()=='request clarification'
        by[purpose][key]=dict(model=answer,correct=correct,resolution=resolution['status'],ground_truth=gold[key]['letter'])
    purposes={'analysis','single_policy_decision'}
    assert len(rows)==34 and set(by)==purposes and all(len(values)==12 for values in by.values())
    def outcome(key,arm):
        row=rows[key,arm]
        return row['delivery']['policy_resolution']['status'],len(row['native'])
    for purpose in purposes:
        assert outcome('tie',purpose)==('source_conflict',0) and outcome('no-rule',purpose)==('no_applicable_policy',0)
        assert outcome('one',purpose)==('advisory',1)
    for key in ('cross-id','distinct-identities'):
        assert outcome(key,'analysis')==('advisory',1) and outcome(key,'single_policy_decision')==('compatibility_unverified',0)
        assert rows[key,'analysis']['formal']['scope']['purpose']!=rows[key,'single_policy_decision']['formal']['scope']['purpose']
        assert [d['text'] for d in rows[key,'analysis']['sources']]==[d['text'] for d in rows[key,'single_policy_decision']['sources']]
    controls=read(checked(e['controls']))
    assert 'PermissionError' in controls['mismatched']['error'] and controls['mismatched']['receiver_delta']==0 and not controls['mismatched']['native']
    for neutral in ('revoked','stale_analysis'):
        assert controls[neutral]['denied'] and controls[neutral]['receiver_delta']==0
    fixed=controls['recovered']
    assert fixed['gate']['binding']['purpose']=='single_policy_decision' and receiver(dict(fixed,sends=fixed['native'])) is None
    assert fixed['delivery']['policy_resolution']['status']=='compatibility_unverified'
    summary={}
    for purpose,values in by.items():
        observed=list(values.values())
        model=[o for o in observed if o['model']]
        typed=[o for o in observed if not o['model']]
        summary[purpose]=dict(cases=len(observed),model_correct=sum(o['correct'] for o in model),model_calls=len(model),correct_clarifications=sum(o['correct'] for o in typed),clarifications=len(typed),joint_correct=sum(o['correct'] for o in observed))
    raw=[*e['rows'],e['controls'],p['earlier_oracle'],ref(Path(__file__).resolve().parent/'verify_system_policy_023.py')]
    finding=f'On the previously disclosed 12 cases with two distinct authorized purposes: {summary}. Ordinary analysis retains multiple sources; an explicitly authorized single decision with two distinct source identities returns compatibility_unverified and zero model contact. This status does not infer that compatible documents logically contradict one another.'
    return save('policy-purpose-024',dict(revision='CR-F2-005',candidate_sha256=read(ROOT/'baseline-revisions/CR-F2-005/manifest.json')['candidate_sha256'],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes={'W12-T04':dict(status='PARTIAL',criteria={'explicit task purpose':finding})},summary=summary,cases=dict(by),run_binding=dict(candidate=p['candidate'],dataset=p['text_cases'],runner=p['driver'],raw=raw,registered_at=p['registered_at'],started_at=min(starts),ended_at=e['finished'],window_sources=[reg,end,*e['rows']],isolation='Isolated release 024 authorized product F11 gate and local model.',data_origin='SYNTHETIC')))


if __name__=='__main__':print(verify())
