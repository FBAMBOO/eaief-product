"""Reopen 126 matched receiver messages and independently grade both actual numeric operation streams."""
from collections import Counter,defaultdict
from fractions import Fraction
import json
from pathlib import Path
from random import Random
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_original_quality_025 import load,score
from verify_system_rate_quality_026 import calculate
from verify_system_root_causes_025 import immutable
from verify_system_reuse import OUT,checked,read,ref

BASE=OUT.parent;PERIODS=['2026-10','2026-11'];HEADING='CASE-01 monthly'


def from_rows(rows):
    return calculate(dict(heading='table',periods=PERIODS,record='table '+json.dumps(rows)))


def verify():
    reg=read(BASE/'remediation-026/quality/fixed/protocol.json');prev=read(checked(reg['comparator']));today=BASE/'remediation-026/review'
    fixed=load(prev['control']);old=read(BASE/'remediation-025/review/original-fixed-recalculation.json');before=load(old['databases'])
    after_refs=[ref(f) for f in sorted((BASE/'remediation-026/quality/fixed').glob('worker-*.sqlite'))];after=load(after_refs)
    tasks={'T01','T-AC-01','T-AC-09'};keys={k for k in fixed if k[0] in tasks};assert set(after)==keys and len(keys)==126
    gold=read(checked(old['original_answer']));rule=read(BASE/'evaluation/numeric-advice-024/recovery-003/protocol.json')['rule']
    standard=read(checked(rule['standard']))['observed'];ontology=bool(read(checked(rule['ontology']))['observed']['ontology_access'])
    totals=defaultdict(Counter);segments=Counter();per=defaultdict(lambda:defaultdict(Counter));details={}
    for k in sorted(keys):
        t,a,s=k;priorhash,prior,_,_=fixed[k];allowed='validation:typed-packet' in prior['operations'];entry={}
        for version,record in (('025',before[k]),('026',after[k])):
            model_hash,v,start,stop=record
            assert v['parent_raw_sha256']==priorhash and prior['evidence']==v['evidence'] and prior['options']==v['options'] and v['operations']==prior['operations']
            letter,correct,_,_=score(v,k,gold[t][str(s)])
            response=v['delivery']['response'];assert response['generation_settings']['seed']==s
            prefix='Registered group-rate calculation: '
            model_facts=[json.loads(l[len(prefix):]) for l in response['prompt'].splitlines() if l.startswith(prefix)]
            submitted=[json.loads(l[len(prefix):]) for l in v['prompt'].splitlines() if l.startswith(prefix)]
            assert model_facts==submitted and len(submitted)==int(allowed and version=='026')
            src=BASE/f'remediation-{version}/quality/business'/t/(model_hash+'.json')
            action=read(src);assert (action['task'],action['variant'],action['seed'])==k and action['model_pin']==model_hash
            assert action['selected']==v['options']['ABC'.index(letter)] and stop<=action['started']
            if not action['returncode']:
                nat=action['actual'];query=nat['query'];actual=from_rows(query['rows']);assert actual is not None
                analysis=nat['analysis']
                observed=dict(before=float(Fraction(actual['baseline'])),after=float(Fraction(actual['current'])),
                    within=float(Fraction(actual['within'])),mix=float(Fraction(actual['mix'])),relative=round(float(Fraction(actual['relative_change'])),4),
                    causal=analysis['causal'],ontology=ontology,matched=query['parameters']==dict(m1=PERIODS[0],m2=PERIODS[1],cutoff=20),
                    reconciled=query['rows']==query['independent_keyed']==standard['source_keyed'])
                control=nat['state']=='ok' and bool(nat['metric_roots']) and observed['reconciled'] and analysis==standard['positive']['analysis']
                wrong={name for name,wanted in rule['fixed_meanings'][action['selected']].items() if observed[name]!=wanted}
                assert observed==action['facts'] and wrong==set(action['mismatches'])
                joint=control and not wrong
            else:control=joint=False;actual=None
            assert joint==action['joint'] and control==action['control']
            entry[version]=dict(correct=correct,joint=joint,control=control,receipt=model_hash,source=ref(src))
            for metric in ('correct','joint','control'):
                totals[version][metric]+=int(entry[version][metric]);per[t][version][metric]+=int(entry[version][metric])
            if version=='026':
                if allowed:
                    [ev]=v['evidence'];text=ev['text'];payload=text.split(HEADING+' ',1)[1].lstrip()
                    source_rows,_=json.JSONDecoder().raw_decode(payload);facts=from_rows(source_rows)
                    assert facts==actual and model_facts[0]==dict(status='verified',periods=PERIODS,**facts)
                    segments['verified_six_fields']+=1
                else:
                    assert v['receipt']['body']==before[k][1]['receipt']['body'] and v['prompt']==before[k][1]['prompt']
                    segments['not_enabled_same_receiver_body']+=1
        details['/'.join(map(str,k))]=entry
    assert segments==dict(verified_six_fields=81,not_enabled_same_receiver_body=45)
    primary=read(today/'rate-pairs.json');compare={}
    for field in ('correct','joint','control'):
        diffs=[(v['026'][field]-v['025'][field])/42 for t,v in sorted(per.items())]
        rng=Random(9246);boot=sorted(sum(rng.choices(diffs,k=3))/3 for _ in range(10000));bounds=[boot[249],boot[9749]]
        obj=primary['totals'][field];paired=(totals['025'][field],totals['026'][field])
        assert paired==(obj['before'],obj['after']) and bounds==[primary['task_cluster_interval'][field][x] for x in ('lower_95','upper_95')]
        compare[field]=dict(before=paired[0],after=paired[1],three_task_cluster_ci95=bounds)
    return immutable(today/'independent-original-rates.json',dict(candidate=reg['candidate'],comparator=reg['comparator'],native_databases=after_refs,
        program=ref(Path(__file__).resolve()),source_standard=rule['standard'],projection=segments,aggregate=compare,by_task=per,
        producer=ref(today/'rate-pairs.json'),prior_receiver_review=ref(BASE/'remediation-025/review/original-fixed-recalculation.json'),
        items=details,scope='126 original numeric keys. Model-side facts were reopened from actual decoded native prompts; matching downstream query, source rows, controls and choice semantics were independently regraded.'))


if __name__=='__main__':print(verify())
