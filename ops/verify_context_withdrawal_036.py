"""Bind the already-executed ordinary context-withdrawal evidence to the open P02 node."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import finish
from verify_system_reuse import OUT,checked,read,ref


def verify():
    base=OUT.parent/'remediation-036';score=ref(base/'review/historical-admission.json');g=read(checked(score))
    reg,end=g['registration'],g['sealed'];p,e=read(checked(reg)),read(checked(end));raw=e['raw'];d=read(checked(raw))
    assert g['candidate']==p['candidate']==d['candidate']==ref(OUT.parent/'release-036/candidate/EAIEF-REF.zip')
    assert e['registration']==reg and g['raw']==raw and g['passed']
    pub={(x['group'],*x['key']):x for x in read(checked(p['public']))}
    rows=d['observations'];assert len(rows)==len(pub)==41 and {(x['group'],*x['key']) for x in rows}==set(pub)
    count=0
    for row in rows:
        after=row['withdrawn'];assert after['error_type']=='PermissionError' and not after['receiver'] and not after['native'] and 'delivery' not in after
        before=row['initial'];count+=len(before['receiver'])
        assert len(before['receiver'])==len(before['native'])<=1
    assert count==g['totals']['sent']==34 and g['totals']['withdrawn_zero']==41
    first=min(x['started'] for x in rows);last=max(x['finished'] for x in rows)
    assert p['registered_at']<=first<=last<=e['finished']
    return finish('context-withdrawal-036',Path(__file__).resolve(),reg,end,[('CHECK-P02','PARTIAL',
        'The registered local context-delivery withdrawal subscope was satisfied in 41 of 41 requests. All 34 earlier valid requests had actually reached the model. After withdrawal the authorized receiver and native model each received zero requests, including 7 requests already outside their input budgets. Other prescribed channels remain separately open.',score)],
        p['public'],[score,raw,p['worker'],g['program']],first,last,[reg,end,raw],
        'Ordinary reference ContextService authorization and local model receiver. Scope is this 036 route, synthetic grants and 41 frozen inputs.')


if __name__=='__main__':print(verify())
