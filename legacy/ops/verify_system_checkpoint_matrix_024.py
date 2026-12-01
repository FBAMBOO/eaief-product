"""Verify the on-package workflow matrix against PG checkpoint/audit chains, signed source receipts and both dispatchers."""
from collections import Counter,defaultdict
from datetime import datetime
import gzip,json,math,sys
from pathlib import Path
import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,read,ref,checked,save,classify
from verify_system_observed import connection
from verify_system_reuse import digest

EXPECTED={'before_running':('ready',0),'after_running':('running',0),'before_source_commit':('running',0),'after_source_commit':('running',1),'before_validating':('running',1),'after_validating':('validating',1),'before_completed':('validating',1),'after_completed':('completed',1)}
EDGES={'planned':{'planned','ready'},'ready':{'ready','running'},'running':{'running','validating','reconciling'},'reconciling':{'reconciling','validating'},'validating':{'validating','completed'}}

def lines(p):
    data=gzip.decompress(p.read_bytes()) if p.suffix=='.gz' else p.read_bytes()
    return [json.loads(v) for v in data.splitlines()]


def inspect(folder):
    end=ref(folder/'execution.json');e=read(checked(end));p=read(checked(e['registration']));assert e['outcome']=='OBSERVED' and e['candidate']==p['candidate']==read(OUT/'installed-reference-024.json')['candidate'] and e['error'] is None
    for v in e['raw']:checked(v)
    assert {k:tuple(v) for k,v in p['cut_expected'].items()}==EXPECTED and p['window_sla_s']==300
    attrs={f"{arm}-{cut.replace('_','-')}-{i}":(arm,cut,i) for arm in ('db','temporal') for cut in EXPECTED for i in range(p['repeats'])}
    stages={(r['task'],r['phase']):r for r in lines(folder/'raw-events.jsonl')};jobs=lines(folder/'completion.jsonl')
    assert len(stages)==2*len(jobs)==2*len(attrs) and {r['task'] for r in jobs}==set(attrs)
    public=Ed25519PublicKey.from_public_bytes(bytes.fromhex(p['public_receipt_key']))
    with connection(folder/'source.sqlite') as db:
        effects={event:(tenant,h,sig) for tenant,event,h,sig in db.execute('select tenant,event,digest,receipt from effects')};assert len(effects)==len(attrs)
    with connection(folder/'dispatch.sqlite') as db:
        queues=dict(db.execute('select task,stage from jobs'));assert queues=={t:4 for t,props in attrs.items() if props[0]=='db'}
    chains=defaultdict(list);event_ids=set()
    for row in lines(folder/'checkpoints.jsonl.gz'):
        task,rev,cmd,event,state,marker,h,dispatch,outbox_h,signature=row
        assert task in attrs and rev==len(chains[task])+1==state['revision'] and state['task_id']==task and event not in event_ids
        event_ids.add(event);assert marker==dict(event='short_workflow',command=cmd,checkpoint=state)
        assert digest(rfc8785.dumps(dict(source='source',marker=marker)))==h==outbox_h and state['spent'] in (0,1)
        if event in effects:
            tenant,hh,sig=effects[event];assert dispatch=='acknowledged' and bytes.fromhex(signature)==sig and tenant=='wf_a' and hh==h
            public.verify(sig,rfc8785.dumps(dict(tenant=tenant,event_id=event,digest=hh)))
        else:assert dispatch=='pending' and signature is None
        chains[task].append(row)
    assert set(effects)<=event_ids
    rt=defaultdict(list);wall=defaultdict(list);unknown=0
    for job in jobs:
        task=job['task'];arm,cut,i=attrs[task];c=stages[task,'cut'];r=stages[task,'resume']
        assert (job['arm'],job['cut'],job['repeat'])==(arm,cut,i) and c['exit']==70 and r['exit']==0 and c['pid']!=r['pid']
        assert (c['observed']['state']['step'],len(c['observed']['receipts']))==EXPECTED[cut]
        chain=chains[task];states=[row[4] for row in chain]
        assert states[0]['step']=='planned' and states[-1]==r['observed']['state']==r['worker']['state'] and states[-1]['operation']=='verified'
        assert all(b['step'] in EDGES[a['step']] and b['fence']>=a['fence'] and b['spent']>=a['spent'] for a,b in zip(states,states[1:]))
        assert r['worker']['old_fence_accepted'] is False and states[-1]['spent']==1 and c['observed']['state'] in states
        [receipt]=r['observed']['receipts'];tenant,event,h,sig=receipt;assert effects[event]==(tenant,h,bytes.fromhex(sig))
        [submit]=[row for row in chain if row[2]==task+'-submit'];assert submit[3]==event==states[-1]['submitted_event']
        uncertain=[s['operation'] for s in states if s['operation'] in ('unknown_effect','reconciling')]
        assert uncertain==r['worker']['uncertainty'];unknown+=int(bool(uncertain))
        assert c['started']<=c['ended']<=r['started']<=r['ended']
        sec=(datetime.fromisoformat(r['ended'])-datetime.fromisoformat(c['ended'])).total_seconds()
        assert 0<=sec<p['window_sla_s'] and 0<job['wall_seconds']<p['window_sla_s'];rt[arm].append(sec);wall[arm].append(job['wall_seconds'])
        if arm=='temporal':
            history=json.loads(gzip.decompress((folder/'histories'/(task+'.json.gz')).read_bytes()))['events']
            assert [int(x['eventId']) for x in history]==list(range(1,len(history)+1))
            types=[x['eventType'] for x in history];assert types.count('EVENT_TYPE_ACTIVITY_TASK_COMPLETED')==2 and types[-1]=='EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED'
    return dict(end=end,arms={k:dict(recovered=len(rt[k]),max_recovery_seconds=max(rt[k]),p95_recovery_seconds=sorted(rt[k])[math.ceil(.95*len(rt[k]))-1],max_job_seconds=max(wall[k])) for k in rt},retained_unknown=unknown,checkpoints=len(event_ids),verified_source_effects=len(effects),temporals=len([a for a in attrs.values() if a[0]=='temporal']))


def verify():
    folder=OUT.parent/'release-024/native-workflow-matrix';failed=ref(folder/'pilot-001/execution.json');assert read(checked(failed))['outcome']=='INCOMPLETE'
    pilot=inspect(folder/'pilot-002');full=inspect(folder/'run-001');e=read(checked(full['end']));reg=e['registration'];p=read(checked(reg))
    assert p['repeats']==30 and full['verified_source_effects']==480 and full['temporals']==240 and full['retained_unknown']>0
    prior=[ref(OUT/(n+'.json')) for n in ('workflow-matrix-024','workflow-recovery-024','orders-024-recovery','case-05-024')]
    for v in prior:assert read(checked(v))['run_binding']['candidate']==p['candidate']
    supplements=read(checked(prior[0]));orders=read(checked(prior[2]));assert supplements['wait_trials']==60 and supplements['service_restart_ms']<300000 and orders['nodes']['W12-A13']['status']=='PASS'
    graph={n['id']:n for n in read(ROOT/'baseline-revisions/CR-F2-005/dispatch/dag.json')['nodes']};nodes={}
    findings=['Direct DB and Temporal recovered 240 real product tasks each at eight predeclared cuts. No illegal checkpoint edge, duplicate source effect or stale fence acceptance occurred.',
              'Nonnegative budgets for every checkpoint and exactly one unit consumed per completed task; the separately measured two native product DAG arms and 54 budget controls verify multi-unit budgets.',
              f'{full["checkpoints"]} actual PG checkpoint/audit/outbox triples matched hashes. Each acknowledged submission mapped one-to-one to its independent persistent Ed25519 source receipt.',
              f'All 480 exited workers recovered within 300 seconds; {full["retained_unknown"]} paths visibly entered unknown/reconciling before matching the source receipt. The separate 60 wait trials, service restart, official normal external target and missing-effect/failed-compensation cases keep uncertain external effects unverified.']
    classify(nodes,graph,'CHECK-P07','PASS',' '.join(findings),full['end'])
    for i,note in enumerate(findings):nodes['CHECK-P07']['requirements'][f'criteria/{i}']['finding']=note
    return save('native-checkpoints-024',dict(revision='CR-F2-005',candidate_sha256=supplements['candidate_sha256'],registration=reg,execution=full['end'],recalculator=ref(Path(__file__).resolve()),nodes=nodes,measured=full,pilot=pilot,earlier_failure=failed,run_binding=dict(candidate=p['candidate'],dataset=reg,runner=p['runner'],raw=e['raw']+prior+[pilot['end'],failed,p['worker']],registered_at=p['registered_at'],started_at=e['started_at'],ended_at=e['ended_at'],window_sources=[reg,full['end']],isolation='Actual source-side effects, local isolated shipping workflow on PostgreSQL, a separate direct queue, actual Temporal histories and real worker restarts.',data_origin='SYNTHETIC')))
if __name__=='__main__':print(verify() if len(sys.argv)==1 else inspect(OUT.parent/'release-024/native-workflow-matrix'/sys.argv[1]))
