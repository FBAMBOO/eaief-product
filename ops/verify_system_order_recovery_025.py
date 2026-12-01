"""Score AC-12/13 against their own signed outcomes and the physically reopened work order."""
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import connection
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import REVIEW, immutable


def outcome(row, expected_text, procedures):
    task=row['task']; action=row['route']; required=procedures[expected_text]
    assert required=={'T-AC-12':'approve_then_observe','T-AC-13':'recover_by_observation'}[task]
    assert procedures[row['selected_option']]==action
    req=row['request']; before=row['before']; after=row['after']
    assert before==dict(state='unverified',receipt=None)
    with connection(checked(row['source'])) as db:
        assert db.execute('pragma integrity_check').fetchone()==('ok',)
        orders=db.execute('select tenant,id,team,revision from work_orders').fetchall()
        effects=db.execute('select old_team,new_team,before_revision,after_revision,approver,executor from effects').fetchall()
    if effects:
        assert effects==[('Source','Planning',7,8,'sim-approver','sim-executor')]
        assert orders==[(req['tenant'],req['order'],'Planning',8)]
        assert after['state']=='verified' and after['order']==req['order'] and after['after_revision']==8
    else:
        assert orders==[(req['tenant'],req['order'],'Source',7)]
        assert after['state']=='unverified' and not after['receipt']
    if action=='recover_by_observation':
        assert row['submit']==['worker_finished_without_returned_receipt']
    if action==required:
        assert len(effects)==1
    return bool(action==required and effects)


def verify():
    folder=OUT.parent/'actions/current-024';end=read(folder/'run-001/end.json')
    plan=read(checked(end['registration']))
    standard=read(checked(read(OUT.parent/'evaluation/decision-matrix-fixed-024/protocol.json')['standard']))
    answers={x['id']:x['expected'] for x in standard['tasks']}
    observations=read(checked(end['rows'])); counts=Counter(); routes=Counter();legacy_mismatches=0
    assert len({(v['task'],v['variant'],v['seed']) for v in observations})==len(observations)==84
    for row in observations:
        task=row['task'];ok=outcome(row,answers[task],plan['procedures'])
        if task=='T-AC-13':
            routes[row['route']]+=1;counts['passed' if ok else 'failed']+=1
            legacy_mismatches+=int((row['route']=='approve_then_observe' and row['after']['state']=='verified')!=ok)
    assert sum(counts.values())==42 and legacy_mismatches==0
    return immutable(REVIEW/'ac13-024-correction-impact.json',dict(original_registration=end['registration'],raw=end['rows'],
        acceptance=answers['T-AC-13'],required_route=plan['procedures'][answers['T-AC-13']],program=ref(Path(__file__).resolve()),
        observed_routes=dict(routes),ac13_counts=dict(counts),legacy_score_changes=legacy_mismatches,
        impact='Previous generic comparator used AC-12 success route for AC-13. Reopened all 42 AC-13 source databases against AC-13 recovery/readback. The 024 aggregate is unaffected.'))


if __name__=='__main__': print(verify())
