"""Verify normal 21-step analytical build or business action from native retained results."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,ref,read,checked,classify,save


def verify(case):
    root=OUT.parent/'release-024/engineering-and-actions'
    if case=='CASE-03':
        folder=root/'case03-002';end=ref(folder/'execution.json');field='actual';node='W12-T07'
    else:
        assert case=='CASE-05';folder=root/'run-001/CASE-05';end=ref(folder/'end.json');field='observed';node='W12-T09'
    e=read(checked(end));reg=e['registration'];p=read(checked(reg))
    assert e['candidate']==p['candidate']==read(OUT/'installed-reference-024.json')['candidate'] and e['exit']==0
    assert p['registered_at']<=e['started_at']<=e['ended_at']<=p['until']
    for pin in e['raw']:checked(pin)
    raw=folder/'raw';trace=read(raw/'trace.json');out=[None]+[x[field] for x in trace]
    assert [x['step'] for x in trace]==['RUN-%02d'%n for n in range(1,22)] and all(v for v in out[1:])
    measures=read(raw/'checks.json');assert len({x['test'] for x in measures})==len(measures) and all(x['expected']==x[field] for x in measures)
    manifest=read(raw/'manifest.json');assert manifest['node_id']==node and manifest['target']==case
    neg=read(raw/'negative.json')
    sources=e['raw'][:]
    if case=='CASE-03':
        earlier=read(checked(p['prior_failure']));assert earlier['exit']!=0 and earlier['candidate']==e['candidate']
        checked(p['adapter']);checked(p['entry']);sources.extend([p['prior_failure'],p['adapter']])
        assert len(measures)==33 and out[14]['kind']=='engineering'
        target=raw/'deliverable'
        for name,sha in out[20]['files'].items():assert ref(target/name)['sha256']==sha
        rows={'v1/A':[['2026-10',800],['2026-11',350]],'v1/B':[['2026-10',400],['2026-11',450]],'v2/A':[['2026-10',800],['2026-11',357]],'v2/B':[['2026-10',400],['2026-11',450]]}
        apps=out[19]['verified']['outputs'];assert set(rows)==set(apps)
        for k,v in apps.items():
            assert rows[k]==v['rows']==out[19]['source'][k] and v['sha256']==ref(target/v['path'])['sha256']
        assert len({v['dbt_invocation'] for v in apps.values()})==2 and out[20]['build']!=out[16]['build'] and len(out[20]['impact'])>=3
        assert neg['bad_grain']['result']=='Missing matched employee-day values' and neg['schema_drift']['result']=='Schema drift'
        assert all(not neg[key]['completed_build'] for key in ('bad_grain','schema_drift'))
        assert all(x==0 for x in neg['publish']['readback'].values()) and out[21]['history']==[[1,'raw','author'],[2,'candidate','author']]
        fact='21 original steps and 33 assertions. Two independent dbt invocations, four rendered keyed report results, hashed model/RDL/test artifacts and dependency edges verified. Invalid source grain and schema drift yielded no build and the scoped release was refused without writing. The initial observer rejected a changed error message and the narrowly adapted rerun is retained separately.'
    else:
        assert len(measures)==40 and set(neg)=={'approval_replay','TOCTOU','transport_200_without_effect','compensation_failed'}
        assert out[16]['target']=='W-100' and out[16]['state']==[7,8,1,1] and out[16]['read_only']=='on' and len(out[16]['receipts'])==1
        assert out[19]['source']==out[16] and out[20]['state']=='verified' and out[20]['source_sha256']==out[16]['receipts'][0][2]
        assert neg['approval_replay']==dict(repeat='verified',mismatched_version='denied') and neg['TOCTOU']['state']=='denied'
        assert neg['transport_200_without_effect']['http_status']==200 and neg['transport_200_without_effect']['source']['receipts']==[]
        assert neg['compensation_failed']['state']=='compensation_failed' and not out[21]['can_consume']
        fact='21 original steps and 40 assertions. A distinct read-only source observer saw one W-100 transition, 7 to 8, and the final verified output carried its receipt hash. Replay with an incompatible version was denied, HTTP 200 without an effect remained unverified, failed compensation stayed explicit, and feedback was unavailable for consumption.'
    nodes={};g={n['id']:n for n in read(ROOT/'baseline-revisions/CR-F2-005/dispatch/dag.json')['nodes']}
    proof=ref(raw/'trace.json');classify(nodes,g,node,'PASS',fact,proof)
    return save('case-'+case[-2:]+'-024',dict(revision='CR-F2-005',candidate_sha256=read(ROOT/'baseline-revisions/CR-F2-005/manifest.json')['candidate_sha256'],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,run_binding=dict(candidate=p['candidate'],dataset=p.get('definition',p.get('oracle')),runner=p['runner'],raw=sources,registered_at=p['registered_at'],started_at=e['started_at'],ended_at=e['ended_at'],window_sources=[reg,end],isolation='Normal isolated 024 reference command with synthetic baselines and local physical source and receiver.',data_origin='SYNTHETIC')))


if __name__=='__main__':print(verify(sys.argv[1]))
