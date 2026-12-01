"""Independent reconstruction of the two 21-step 024 original resource and knowledge cases."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,ref,read,checked,classify,save
from verify_system_observed import connection


def resource(folder,p,e):
    raw=folder/'raw';assert e['exit']==0
    for pin in e['raw']:checked(pin)
    checked(p['original_driver']);checked(p['driver']);checked(p['reused_protocol'])
    src=read(raw/'observations.json');tr=read(raw/'trace.json');assert [v['step'] for v in tr]==['RUN-%02d'%i for i in range(1,22)] and all(v['evidence'] and v['status'].startswith('OBSERVED') for v in tr)
    checks=read(raw/'checks.json');assert len(checks)==len({v['test'] for v in checks})==144 and all(v['expected']==v['observed'] for v in checks)
    assert set(src['views'])=={'U%02d'%i for i in range(1,10)} and src['authority']['denied_status']==src['withdrawal_status']==403
    digests={r[2]:r[-1] for r in src['authority']['source_digests_after']}
    for group in ('normal','tight','missing','contrary'):
        x=src[group];s=x['source'];y=x['comparison'];c=y['context_chain']
        source_bytes=(json.dumps(s,ensure_ascii=False,indent=2)+'\n').encode() if group=='normal' else json.dumps(s,ensure_ascii=False,sort_keys=True).encode()
        digest=sha256(source_bytes).hexdigest()
        assert digest==x['source_sha256']==y['source_sha256']==digests[s['scenario']]
        balance=max(0,s['baseline']['demand']-s['baseline']['capacity']);assert y['initial_unmet']==balance and y['causal_claim']=='unsupported'
        for option in s['options']:
            price=option['units']*option['unit_cost'];extra=option['units']*option['unit_capacity'];budget=s.get('budget')
            assert y['options'][option['id']]==dict(cost=price,extra_capacity=extra,remaining_unmet=max(0,balance-extra),feasible=price<=budget if budget is not None else None)
        assert not c['staffing_authorized'] and not c['model_inference']
        if group=='missing':assert c['status']=='missing_evidence' and 'v2' not in c
        else:assert c['staffing_gate']['decision']=='Blocked' and c['descriptive_gate']['decision']=='Ready' and c['v1']['reference']!=c['v2']['reference'] and len(set(c['receipts']))==2
    return p['reused_protocol'],e['raw']+[p['driver'],p['original_driver']],'21 original steps and 144 original assertions. Independent arithmetic on four physical source readbacks confirms both cost projections, short and missing budgets and counterevidence. The three permitted descriptive branches generated distinct receipted contexts. The current nine-view application blocked implementation and stale access; four source hashes stayed identical. Scope is business comparison only.'


def verify(case):
    assert case=='CASE-04'
    node,group,method='W12-T08','resource-case',resource
    folder=OUT.parent/'release-024'/group/'run-001';end=ref(folder/'execution.json');e=read(checked(end));reg=e['registration'];p=read(checked(reg))
    assert e['candidate']==p['candidate']==read(OUT/'installed-reference-024.json')['candidate'] and p['nodes']==[node] and p['registered_at']<=e['started_at']<=e['ended_at']<=p['until']
    dataset,sources,fact=method(folder,p,e);nodes={};g={n['id']:n for n in read(ROOT/'baseline-revisions/CR-F2-005/dispatch/dag.json')['nodes']}
    classify(nodes,g,node,'PASS',fact,end)
    return save('case-'+case[-2:]+'-024',dict(revision='CR-F2-005',candidate_sha256=read(ROOT/'baseline-revisions/CR-F2-005/manifest.json')['candidate_sha256'],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,run_binding=dict(candidate=p['candidate'],dataset=dataset,runner=p['runner'],raw=sources,registered_at=p['registered_at'],started_at=e['started_at'],ended_at=e['ended_at'],window_sources=[reg,end],isolation='Isolated reference instance and local native source stores.',data_origin='SYNTHETIC')))
if __name__=='__main__':print(verify(sys.argv[1]))
