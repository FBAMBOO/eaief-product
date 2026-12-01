"""Recompute the W03 frozen experiment, engine applicability and two on-package source effects."""
from collections import Counter
import gzip,json,math,shutil,sys
from pathlib import Path
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,read,ref,checked,save,classify
sys.path.insert(0,str(ROOT/'tests/workflow'))
from independent_engines import audit


def records(p):return [json.loads(v) for v in gzip.decompress(p.read_bytes()).splitlines()]


def verify():
    d=OUT.parent/'release-024/w03-recovery-matrix/run-001';end=ref(d/'execution.json');e=read(checked(end));reg=e['registration'];p=read(checked(reg));raw=d/'raw'
    assert e['exit']==0 and p['candidate']==e['candidate']==read(OUT/'installed-reference-024.json')['candidate']
    assert p['registered_at']<=e['started_at']<=e['ended_at']<=p['until']
    for f in e['raw']:checked(f)
    fixture=read(checked(p['original_source']));assert fixture['inputs']==p['frozen_input_hashes']
    for name,h in fixture['inputs'].items():assert ref(ROOT/'.runtime/verified'/name)['sha256']==h
    with TemporaryDirectory(prefix='eaief-review-w03-') as work:
        scratch=Path(work)/'data';shutil.copytree(raw,scratch);measured=audit(scratch)
    assert measured['frozen_pairs']==240 and measured['observed_exits']==480 and measured['temporal_histories']==240 and measured['failure_shapes']==8
    m=read(raw/'manifest.json');assert m['replay'].startswith('tests/workflow/recovery_engines.py ') and set(m['matrix'])=={'short','long_wait'}
    pairs=records(raw/'frozen-pairs/matched/pairs.jsonl.gz');table=read(raw/'frozen-pairs/matched/metrics.json')
    timings={};queue={}
    for eng in ('db','temporal'):
        values=[];total=[]
        for pair in pairs:
            v=pair['engines'][eng];obs=v['observations'];assert v['ok'] and obs['cut']['marker']==pair['cut']
            ms=(obs['resume']['completed_perf_ns']-obs['cut']['killed_perf_ns'])/1e6
            assert math.isclose(ms,v['kill_to_verified_ms'],abs_tol=.001) and 0<ms<=v['dispatch_to_verified_ms']+.01
            assert obs['resume']['outcome']=='completed' and obs['resume']['stale_accepted'] is False
            values.append(ms);total.append(v['dispatch_to_verified_ms'])
        rank=math.ceil(.95*len(values))-1
        assert math.isclose(sorted(values)[rank],table['timings_p95_ms'][eng]['kill_to_verified_ms'],abs_tol=.001)
        assert math.isclose(sorted(total)[rank],table['timings_p95_ms'][eng]['dispatch_to_verified_ms'],abs_tol=.001) and max(values)<300000
        timings[eng]=dict(rto_p95_ms=sorted(values)[rank],rto_max_ms=max(values),dispatch_p95_ms=sorted(total)[rank])
    assert table['db_jobs']==[[2,'done',240]]
    wait=raw/'frozen-pairs/waiting';w=read(wait/'temporal-metrics.json')
    trials=records(wait/'temporal-histories.jsonl.gz');assert {r['intent'] for r in trials}=={f'{s}-{n}' for s in ('before','after') for n in range(30)}
    for t in trials:
        assert t['outcome']=='verified' and t['effects']==[[t['intent'],3]] and len(t['calls'])==2 and t['history']['events'][-1]['eventType']=='EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED'
    before=read(wait/'temporal-wait-before.json')['events'];after=read(wait/'temporal-wait-after.json')['events']
    assert [(x['eventId'],x['eventType']) for x in before]==[(x['eventId'],x['eventType']) for x in after[:len(before)]] and after[-1]['eventType']=='EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED'
    assert w['server_kill_restart_workflow_result']=='verified' and w['restored_source_count']==1 and w['failed']==0 and w['restart_to_observed_ms']<300000
    product=read(raw/'product-comparison/comparison.json');assert product['direct']==product['temporal']==product['expected'] and product['wall_seconds']<300
    for side in ('direct','temporal'):
        assert measured[side]['effect_rows']==1 and measured[side]['quota_spent']==[1,6] and measured[side]['fence']==2
    source=ref(OUT/'orders-024-recovery.json');other=read(checked(source));assert other['run_binding']['candidate']==e['candidate'] and other['nodes']['W12-A13']['status']=='PASS'
    budget=ref(OUT/'workflow-recovery-024.json');assert read(checked(budget))['run_binding']['candidate']==e['candidate']
    graph={n['id']:n for n in read(ROOT/'baseline-revisions/CR-F2-005/dispatch/dag.json')['nodes']};nodes={}
    fact='The frozen task, budget and eight checkpoint cut points were exercised 30 times per cut on both engines: 480 real exits, 480 recovered with the exact expected source result and no duplicate or stale effect. Every source commit matched audit and checkpoint. All 60 waiting trials and the service restart completed with one effect. The two additional on-package Direct/Temporal executions separately matched their signed sources, independent ledgers and the frozen postcondition. No negative quota or successful unverified state. Local bounded jobs use Direct; durable wait is justified only for an observed signal and restart requirement.'
    classify(nodes,graph,'W03-T03','PASS',fact,ref(raw/'manifest.json'))
    note='Original worker matrix and two current product arms individually reconstructed. The registered frozen worker is distinct from the distributed reference implementation; its 480 process exits are scoped separately from the two on-package paths.'
    classify(nodes,graph,'CHECK-P07','PARTIAL',note,ref(raw/'manifest.json'))
    return save('workflow-matrix-024',dict(revision='CR-F2-005',candidate_sha256=read(ROOT/'baseline-revisions/CR-F2-005/manifest.json')['candidate_sha256'],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,timings=timings,wait_trials=60,service_restart_ms=w['restart_to_observed_ms'],matrix=m['matrix'],raw_reconciler=ref(ROOT/'tests/workflow/independent_engines.py'),run_binding=dict(candidate=p['candidate'],dataset=p['original_source'],runner=p['runner'],raw=e['raw']+[budget,source],registered_at=p['registered_at'],started_at=e['started_at'],ended_at=e['ended_at'],window_sources=[reg,end],isolation='Same-host synthetic isolated Direct and Temporal workflows, original fixtures and two separately signed on-package source arms.',data_origin='SYNTHETIC')))
if __name__=='__main__':print(verify())
