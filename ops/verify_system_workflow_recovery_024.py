"""Independently match two native workflow engines to their source effects and budget authorities."""
from pathlib import Path
import sys
import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import ROOT,OUT,read,ref,checked,connection,save
from verify_system_reuse import digest


def verify():
    folder=OUT.parent/'release-024/workflow-recovery/run-001';end=ref(folder/'execution.json');e=read(checked(end));reg=e['registration'];p=read(checked(reg))
    assert e['codes']=={'budget':0,'paired':0} and e['candidate']==p['candidate']==read(OUT/'installed-reference-024.json')['candidate']
    raw=[p['dataset']['budget']];keys=set();metrics={}
    for name,v in e['groups'].items():
        grp=read(checked(v));assert grp['exit']==0 and grp['registration']==reg and grp['candidate']==e['candidate'];raw.extend([v,*grp['raw']])
    assert all(checked(v) for v in raw)
    checks=read(folder/'budget/raw/checks.json');assert len(checks)==54 and all(r['expected']==r['actual'] for r in checks)
    pair=folder/'paired/raw';comp=read(pair/'comparison.json');assert comp['direct']==comp['temporal']==comp['expected'] and comp['wall_seconds']<300
    for arm in ('direct','temporal'):
        d=pair/arm
        with connection(d/'ledger.sqlite') as db:
            assert db.execute('select id,state,fence from steps order by id').fetchall()==[('one','completed',2),('two','ready',0)]
            assert db.execute('select unit,capacity,held,spent from accounts order by unit').fetchall()==[('calls',1,0,1),('tokens',6,0,6)]
            assert db.execute('select count(*) from reservations').fetchone()==(0,)
            states=[r[0] for r in db.execute("select state from events where step='one' order by revision")]
            assert states==['ready','blocked','ready','running','blocked','ready','running','reconciling','validating','completed']
        with connection(d/'verified-receipts.sqlite') as db:[(intent,step,fence,event,h,proof)]=db.execute('select intent,step,fence,event,digest,receipt from effects').fetchall()
        with connection(d/'postgres/independent-effects.sqlite') as db:assert db.execute('select tenant,event,digest,receipt from effects').fetchall()==[('wf_a',event,h,proof)]
        chain=read(d/'postgres/checkpoint-chain.json');[submit]=[r for r in chain if r[3]['command']=='submit']
        assert (submit[2]['submitted_event'],submit[2]['operation_key'],submit[2]['fence'],submit[2]['step_id'])==(event,intent,fence,step) and fence==2
        assert h==digest(rfc8785.dumps({'source':'source','marker':submit[3]}))
        pub=bytes.fromhex(read(d/'postgres/manifest.json')['public_receipt_key']);keys.add(pub)
        Ed25519PublicKey.from_public_bytes(pub).verify(proof,rfc8785.dumps(dict(tenant='wf_a',event_id=event,digest=h)))
        metrics[arm]=dict(effect=event,signature_sha256=digest(proof),states=states,pg_steps=len(chain))
    assert len(keys)==2
    events=read(pair/'history.json')['events'];assert [int(r['eventId']) for r in events]==list(range(1,len(events)+1))
    types=[r['eventType'] for r in events];assert types.index('EVENT_TYPE_WORKFLOW_EXECUTION_SIGNALED')<types.index('EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED') and len(events)==21
    nodes={k:dict(status='PARTIAL',criteria=dict(engines='Two isolated native engines independently matched their separate PostgreSQL chain, signed persistent sender/receiver receipts, quota, retired fence and recovery states.',budget='54 local budget assertions checked against frozen expectations.',remaining='This run exercised one product path per engine and records both. The 240 historical path pairs are outside the 024 measured denominator.')) for k in ('CHECK-P07','W03-T03')}
    return save('workflow-recovery-024',dict(revision='CR-F2-005',candidate_sha256=read(ROOT/'baseline-revisions/CR-F2-005/manifest.json')['candidate_sha256'],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,measurements=metrics,wall_seconds=comp['wall_seconds'],run_binding=dict(candidate=p['candidate'],dataset=reg,runner=p['runner'],raw=raw,registered_at=p['registered_at'],started_at=e['started_at'],ended_at=e['ended_at'],window_sources=[reg,end],isolation='Two same-host isolated product engines with separate ledgers and independent signed source effects.',data_origin='SYNTHETIC')))
if __name__=='__main__':print(verify())
