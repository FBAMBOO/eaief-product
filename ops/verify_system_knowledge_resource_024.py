"""Independent reconstruction of the two 21-step 024 original resource and knowledge cases."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,ref,read,checked,classify,save
from verify_system_observed import connection


def knowledge(folder,p,e):
    gold=read(checked(p['previously_revealed_answers']))['outputs'];commit=read(checked(p['commitment']))
    assert len(gold)==commit['cases']==9 and commit['salted_expected_sha256']==p['previously_revealed_answers']['sha256']
    assert commit['input_sha256']==p['dataset']['sha256'] and set(e['codes'].values())=={0}
    sources=[p['commitment'],p['previously_revealed_answers']];keysets=[]
    for name in ('first','fresh'):
        end=e['groups'][name];sources.append(end);g=read(checked(end));raw=folder/name/'raw'
        assert g['candidate']==p['candidate'] and g['registration']==e['registration'] and g['exit']==0
        for pin in g['raw']:checked(pin)
        sources.extend(g['raw']);m=read(raw/'manifest.json')
        assert m['binding']['scope']==p['scopes']['W12-T10'] and m['binding']['candidate']==p['candidate'] and m['steps']==21
        for file,digest in m['evidence'].items():assert ref(raw/file)['sha256']==digest
        trace=read(raw/'trace.json');assert [v['step'] for v in trace]==['RUN-%02d'%i for i in range(1,22)]
        obs=[None]
        for v in trace:
            path=raw/v['observation'];assert ref(path)['sha256']==v['sha256'];obs.append(read(path))
        assert obs[10]['preverification_read']['denied'] and obs[15]['self_approval']['denied'] and obs[15]['old_approval']['denied']
        assert obs[17]['actual_physical_index_still_contains'] and obs[17]['operational_read']['denied'] and obs[18]['reopen']['denied']
        assert obs[20]['direct_read']['denied'] and obs[20]['restored_read']['denied'] and obs[20]['restore_count']==0
        assert read(raw/'predictions.json')==gold==obs[21]['predictions']
        a=read(raw/'inventory-validation.json');assert a['emitted']==a['gold']==a['independent_readback']==[['2026-11','lot-A',8,2,4],['2026-11','lot-B',6,1,6]]
        with connection(raw/'knowledge.sqlite') as db:
            history=db.execute('select state_revision,state,actor,reason from history where revision=2 order by state_revision').fetchall()
            assert [list(v) for v in history]==obs[16]['source_transition_readback'] and list(history[-1])==obs[17]['source_state']
            assert [(h[1],h[2]) for h in history]==[('raw','author'),('candidate','author'),('verified','verifier'),('accepted','business_approver'),('active','publisher'),('revoked','security')]
        for store in ('index','reuse'):
            with connection(raw/(store+'.sqlite')) as db:assert db.execute('select count(*) from projection').fetchone()==(0,)
        with connection(raw/'native-authority.sqlite') as db:
            keys=set();signed=db.execute('select tenant,kind,statement,signature from attestations').fetchall()
            assert len(signed)==4
            for tenant,kind,body,signature in signed:
                signer=json.loads(body)['signer'];assert signer=={'validation':'verifier','approval':'business_approver'}[kind]
                [(public,)]=db.execute('select distinct public_key from principals where tenant=? and principal=? and role=?',(tenant,signer,signer)).fetchall()
                Ed25519PublicKey.from_public_bytes(public).verify(signature,body);keys.add(public)
            assert len(keys)==2;keysets.append(keys)
    assert keysets[0].isdisjoint(keysets[1])
    return p['dataset'],sources,'Two fresh 21-step traces with distinct signing keys. All nine typed outputs match the previously disclosed oracle in each run. Four signed statements per run, the native state history and two independent physical projections confirm independent approval, scoped activation, withdrawal, rejection after index lag and zero restored active items.'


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
        digest=sha256(json.dumps(s,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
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
    node,group,method={'CASE-04':('W12-T08','resource-case',resource),'CASE-06':('W12-T10','knowledge-case',knowledge)}[case]
    folder=OUT.parent/'release-024'/group/'run-001';end=ref(folder/'execution.json');e=read(checked(end));reg=e['registration'];p=read(checked(reg))
    assert e['candidate']==p['candidate']==read(OUT/'installed-reference-024.json')['candidate'] and p['nodes']==[node] and p['registered_at']<=e['started_at']<=e['ended_at']<=p['until']
    dataset,sources,fact=method(folder,p,e);nodes={};g={n['id']:n for n in read(ROOT/'baseline-revisions/CR-F2-005/dispatch/dag.json')['nodes']}
    classify(nodes,g,node,'PASS',fact,end)
    return save('case-'+case[-2:]+'-024',dict(revision='CR-F2-005',candidate_sha256=read(ROOT/'baseline-revisions/CR-F2-005/manifest.json')['candidate_sha256'],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,run_binding=dict(candidate=p['candidate'],dataset=dataset,runner=p['runner'],raw=sources,registered_at=p['registered_at'],started_at=e['started_at'],ended_at=e['ended_at'],window_sources=[reg,end],isolation='Isolated reference instance and local native source stores.',data_origin='SYNTHETIC')))
if __name__=='__main__':print(verify(sys.argv[1]))
