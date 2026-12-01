"""Compare the producer's four proposed root segments to the native 024 records by identity."""
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_root_causes_025 import BASE, REVIEW, immutable, reopen
from verify_system_reuse import OUT, read, ref
from verify_system_shard_completion import key, lines, pin
from verify_system_018_business import models
from verify_system_observed import connection

GROUPS = {
    'model_disagrees_with_native_facts': {'numeric','metadata','catalog','resource'},
    'model_selects_incompatible_guarded_route': {'gate','budget','context','host','knowledge','replica','scoring'},
    'model_selects_incomplete_workflow': {'orders-run-001','orders-T05','engineering'},
    'policy_no_retrieved_basis': {'policy'},
}


def verify():
    candidate, failed, _, tally = reopen()
    producer=read(BASE/'root-causes/summary.json'); table=lines(pin(producer['records']))
    assert candidate==producer['candidate'] and len(table)==len(failed)==len({key(r) for r in table})
    assert set(failed)=={key(r) for r in table}
    ev=OUT.parent/'evaluation'
    actual={m:models(ref(ev/f'decision-matrix-{m}-024/result.json')) for m in ('fixed','free')}
    oracle=read(pin(read(ev/'decision-matrix-fixed-024/protocol.json')['preexisting_key']))
    counts=Counter(); guards=Counter()
    for row in table:
        k=key(row);card,mechanism,guard,model,raw=failed[k]
        assert row['guard']==guard and row['card']==card and row['native']==raw
        linked=next(r for r in lines(pin(row['shard'])) if key(r)==k)
        assert not linked['native']['passed'] and linked['native']['group']==row['group'] and row['group'] in GROUPS[row['cause']]
        assert row['expected_letter']==oracle[k[0]][str(k[2])]
        for arm,model_row in row['model'].items():
            h,choice,options,receiver,_,_=actual[arm][k]
            assert linked[arm]['trace']==model_row['trace'] and model_row['trace'].endswith(h)
            assert model_row['receiver_sha256']==receiver and options['ABC'.index(model_row['letter'])]==choice==model_row['choice']
            assert options['ABC'.index(row['expected_letter'])]==row['expected']
        assert row['model']['fixed']['trace'].endswith(model)
        if row['group']=='policy':
            with connection(pin(raw['file'])) as db:
                blob=db.execute('select raw from cells where variant=? and seed=?',k[1:]).fetchone()[0]
            log=json.loads(blob);assert log['retrieval']['returned']=={} and log['retrieval']['pins']==[] and log['final']==row['observation']['final']
            assert mechanism=='citation_abstention'
        else:
            assert mechanism=='incorrect_fixed_proposal'
        counts[row['cause']]+=1;guards[str(guard)]+=1
    result=dict(revision='CR-F2-005',candidate=candidate,program=ref(Path(__file__).resolve()),product_counts=dict(tally),
                producer=ref(BASE/'root-causes/summary.json'),key_mapping=producer['records'],matched_distinct_keys=len(failed),
                cause_counts=dict(counts),failed_key_guard_fields=dict(guards),previous_independent_audit=ref(REVIEW/'independent-024-native.json'),
                interpretation='Operation-level cause segments verified from typed native sources and matched receiver choices. Causes of model internals are undetermined. A missing guard field is unmeasured.')
    return immutable(REVIEW/'cause-mapping.json',result)


if __name__=='__main__': print(verify())
