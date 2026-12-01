"""Enroll a distinct 035/036 qualification using its real original-gate receipts and native clocks."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import finish
from verify_system_reuse import OUT,checked,read,ref


def verify(version):
    if version=='035':from verify_reference_gate_035 import verify as grade
    elif version=='036':from verify_system_retrieval_gate_036 import verify as grade
    else:raise ValueError('Expected 035 or 036')
    score=grade();r=read(checked(score));reg,end=r['registration'],r['sealed']
    p,execution=read(checked(reg)),read(checked(end))
    assert execution['registration']==reg and r['candidate']==p['candidate']==execution['candidate']==ref(OUT.parent/f'release-{version}/candidate/EAIEF-REF.zip')
    assert r['margin']==-.05 and set(r['regimes'])=={'free','fixed'}
    windows=[];raw=[score,r['program'],p['source_builder']]
    for mode in ('fixed','free'):
        segment=execution['regimes'][mode];g=r['regimes'][mode]
        assert g['per_arm']==72 and len(g['keys'])==144 and g['noninferior']==(g['paired_ci95'][0]>=-.05)
        assert len(set((k['task'],k['seed'],k['arm']) for k in g['keys']))==144
        raw.extend(segment['sources']+segment['rows']);count=0
        for pin in segment['rows']:
            with closing(sqlite3.connect(checked(pin).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
                assert db.execute('pragma integrity_check').fetchone()==('ok',)
                n,lo,hi=db.execute('select count(*),min(started),max(finished) from cells').fetchone()
            count+=n;windows.append((lo,hi,pin))
        assert count==144
    passed=all(v['noninferior'] for v in r['regimes'].values());assert r['all_noninferior']==passed
    start=min(a for a,_,_ in windows);stop=max(b for _,b,_ in windows)
    assert p['registered_at']<=start<=stop<=execution['finished']
    message=('Both original paired noninferiority regimes met their criterion.' if passed
             else 'At least one original paired noninferiority regime missed the registered margin.')
    return finish('model-qualification-'+version,Path(__file__).resolve(),reg,end,
        [('TRIAL-I-EVALUATION','PARTIAL' if passed else 'FAIL',message,score)],p['public_metadata'],raw,start,stop,
        [reg,end,*[pin for a,b,pin in windows if a==start or b==stop]],
        'Native choices, frozen original synthetic evidence, 24 tasks x 3 seeds x 2 arms in each of two budget regimes on the independently identified archive '+version+'.')


if __name__=='__main__':print(verify(sys.argv[1]))
