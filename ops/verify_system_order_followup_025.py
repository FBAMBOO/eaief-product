"""Bind 025 AC-12 and AC-13 selections to their own acceptance conditions and source readbacks."""
from collections import Counter,defaultdict
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_order_recovery_025 import outcome
from verify_system_original_quality_025 import load
from verify_system_root_causes_025 import BASE,REVIEW,immutable
from verify_system_reuse import OUT,checked,read,ref


def verify():
    previous=read(REVIEW/'original-fixed-recalculation.json')
    fixed=load(previous['databases']);old=read(checked(previous['original_protocol']))
    tasks={x['id']:x['expected'] for x in read(checked(old['standard']))['tasks']}
    attempt=BASE/'quality/workflows/orders/attempt-001';execfile=attempt/'execution.json';received=read(execfile)
    end=read(attempt/'run-001/end.json');plan=read(checked(end['registration']))
    assert plan['candidate']==received['candidate']==previous['candidates']['025']
    rows=read(checked(end['rows']));keys={(r['task'],r['variant'],r['seed']) for r in rows}
    assert len(keys)==len(rows)==84 and keys=={k for k in fixed if k[0] in ('T-AC-12','T-AC-13')}
    route_matches=defaultdict(Counter);passes=Counter();bad_legacy=Counter()
    for v in rows:
        t=v['task'];k=t,v['variant'],v['seed'];pin,raw,_,_=fixed[k]
        choice=raw['delivery']['response']['content'].strip()
        assert v['model_row']==pin and v['choice']==choice and v['selected_option']==raw['options']['ABC'.index(choice)]
        assert received['started_at']<=v['started']<=v['finished']<=received['ended_at']
        ok=outcome(v,tasks[t],plan['procedures']);route_matches[t][v['route']]+=1;passes[t]+=int(ok)
        bad_legacy[t]+=int(ok!=(v['route']=='approve_then_observe' and v['after']['state']=='verified'))
    return immutable(REVIEW/'ac12-ac13-source-recalculation.json',dict(candidate=plan['candidate'],model_basis=ref(REVIEW/'original-fixed-recalculation.json'),
        program=ref(Path(__file__).resolve()),source_comparator=ref(Path(__file__).with_name('verify_system_order_recovery_025.py')),runtime=ref(execfile),
        registration=end['registration'],native= end['rows'],correct=passes,routes=route_matches,
        differences_from_deprecated_generic_scorer=bad_legacy,previous_reassessment=ref(REVIEW/'ac13-024-correction-impact.json'),
        scope='84 real source-backed work-order keys independently rescored. Failed transport proposals and accepted/verified readbacks remain distinct.'))


if __name__=='__main__': print(verify())
