"""Verify live, post-close and immediate cleanup observations on the creating SQLite thread."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,read,ref,checked,save


def verify():
    front=OUT.parent/'release-024/owned-handles';folder=front/'run-004'
    end=ref(folder/'execution.json');e=read(checked(end));reg=e['registration'];p=read(checked(reg))
    assert e['exit']==0 and e['candidate']==p['candidate']==read(OUT/'installed-reference-024.json')['candidate']
    assert p['registered_at']<=e['started_at']<=e['ended_at']
    proofs=e['raw'][:]
    for pin in proofs:checked(pin)
    n=read(folder/'native.json')
    assert n['native_commit_rollback_and_close'] and n['immediate_removals']==3
    copies=[]
    for i,(mode,count) in enumerate([('reviewed-first',12),('reviewed-restart',12),('archived-eight',8)]):
        observed=read(folder/(mode+'.json'));owners=observed['owner_observations']
        assert observed['immediate_removal'] and observed['views']==n['views'][i] and len(observed['views'])==(8 if i==2 else 9)
        assert len(owners)==observed['created']==count and {row['sequence'] for row in owners}==set(range(sum(copies),sum(copies)+count))
        for row in owners:
            assert row['file']=='source_refs.sqlite' and row['owner']==row['owner_after_return'] and row['when_open']==['readable',1] and row['native_after_return']==['closed','Cannot operate on a closed database.']
            assert observed['opened_at']<=row['opened_at']<=row['leaving_transaction_at']<=row['closed_at']<=observed['ended_at']
        copies.append(count)
    assert sum(copies)==n['actual_connections_observed']==n['owner_verified_closed']==32
    history=[ref(front/('run-%03d'%i)/'execution.json') for i in (1,2,3)]
    for h in history:checked(h)
    return save('owned-handles-024',dict(revision='CR-F2-005',candidate=p['candidate'],status='OBSERVED',registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),evidence=proofs,earlier_attempts=history,per_mode=copies,immediate_removals=3,scope='32 retained references were readable before, and closed after, the transaction on their owning thread. All private directories removed immediately after the three ordinary openings. Coordinator thread restrictions are separate observations. This supplements the installed 024 evidence.'))

if __name__=='__main__':print(verify())
