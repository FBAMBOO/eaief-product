"""Reconcile the eight open nodes and the host's registered weights at the 036 result boundary."""
from hashlib import file_digest
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,ROOT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent
CAPTURE='5410aad9ec6151821b69db2a8ba9d38022496c16482e43a51361e1c73e140f41'
SELF=Path(__file__).resolve()


def verify():
    ledger=ref(BASE/'dispatch'/('ledger-'+CAPTURE+'.json'));assert ledger['sha256']==CAPTURE
    snapshot=read(checked(ledger));prior=ref(BASE/'remediation-033/review/open-node-inventory.json');old=read(checked(prior))
    assert set(snapshot['measured_open'])==set(old['nodes']) and len(snapshot['measured_open'])==8 and not snapshot['ready']
    links={}
    def report(label,path):
        p=ref(BASE/path);links[label]=p;return read(checked(p))
    matched=report('projected_035_1p5','remediation-036/weight-applicability/input-equivalence.json')
    grades={v:report('qualification_'+v,'review/model-qualification-'+v+'.json') for v in ('030','035','036')}
    original=report('original_036','remediation-036/review/overall-gate.json')
    blind=report('new_blind_036','remediation-036/review/blind-fresh.json')
    decide=report('outcome_036','remediation-036/review/outcome.json')
    normal=report('withdrawal_036','review/context-withdrawal-036.json')
    hist=report('historical_036','remediation-036/review/historical-admission.json')
    legacy=report('source_034','review/source-legal-preview-034.json')
    preview=report('legacy_034','remediation-034/ordinary-source-N/independent-review.json')
    larger=report('separately_registered_1p5','remediation-033/model-1p5/review/overall-gate.json')
    cold=report('installation_036','remediation-036/review/installation.json')
    cost=report('separately_measured_resources','remediation-033/model-1p5/review/cost.json')
    supply=report('admitted_weight','evaluation/model-supply-1p5-001/supply-admission-receipt.json')
    a=report('original_protocol_030','remediation-030/gate/registration.json')
    b=report('original_protocol_035','remediation-035/gate/registration.json')
    assert all(grades[v]['nodes']['TRIAL-I-EVALUATION']['status']=='FAIL' for v in grades)
    assert original['candidate']==blind['candidates']['036']==decide['candidate']==cold['candidate']
    assert not (original['all_noninferior'] or blind['blind_noninferior_in_both'] or decide['blind_met'] or decide['original_met'])
    assert normal['nodes']['CHECK-P02']['status']=='PARTIAL' and normal['run_binding']['candidate']==hist['candidate']==original['candidate']
    assert hist['totals']['n']==hist['totals']['withdrawn_zero']==41 and hist['totals']['sent']==34 and hist['checks']['all_withdrawals_zero']
    assert legacy['run_binding']['candidate']==preview['candidate'] and legacy['nodes']['SYS-T-AC02-N']['status']==legacy['nodes']['W12-A02']['status']=='PARTIAL'
    assert preview['ordinary_result']=='PASS' and preview['whole_original_case']=='PARTIAL' and preview['read_only_connections']==4
    assert preview['independent_processes']==2 and preview['persisted_migration_events']==preview['changed_database_or_directory_contents']==0
    assert matched['new_035_1p5_native_inference_count']==0 and matched['candidate']==b['candidate']
    assert all(v['identical_projected_whole_wire_body']==v['keys']==144 and v['old_1p5_observed_eos']==144 for v in matched['groups'].values())
    frozen={k:v['frozen_fields'] for k,v in a['sources'].items()}
    assert {k:v['frozen_fields'] for k,v in b['sources'].items()}==frozen and len({v['model_sha256'] for v in frozen.values()})==1
    small=frozen['fixed']['model_sha256'];big=supply['sha256'];assert small!=big==larger['model_sha256']==matched['research_weight']
    assert a['maximum_concurrent_models']==b['maximum_concurrent_models']==3
    for f in frozen.values():assert f['cost_ceiling']==dict(input_plus_output_tokens=1024,output_tokens=2,external_usd=0)
    assert (frozen['fixed']['source_characters'],frozen['free']['source_characters'])==(640,'natural')
    assert cost['generation_token_ceiling']==2 and cost['total_token_ceiling']==1024 and cost['external_usd_budget']==0
    manifest=BASE/'remediation-036/weight-applicability/cache-at-capture.json'
    root=Path(supply['verified_cache']).resolve().parent
    if not manifest.exists():
        names=[]
        for p in sorted(root.glob('*.gguf')):
            with p.open('rb') as f:h=file_digest(f,'sha256').hexdigest()
            names.append(dict(file=p.name,bytes=p.stat().st_size,sha256=h))
        immutable(manifest,dict(directory=str(root),scope='GGUF assets in the registered local evaluation cache at capture',files=names))
    cache=read(manifest)
    assert Path(cache['directory']).samefile(root)
    for row in cache['files']:
        path=root/row['file']
        with path.open('rb') as f:assert file_digest(f,'sha256').hexdigest()==row['sha256']
        assert path.stat().st_size==row['bytes']
    hashes={r['sha256'] for r in cache['files']};assert hashes=={small,big}
    models=dict(cache_at_capture=ref(manifest),observed_files=cache['files'],frozen_model=small,
        admitted_cached_matches_for_original=[small],untested_models_inside_original_registration=[],
        separately_tested_research_model=big,research_gate_candidate=larger['candidate'],
        independent_asset_supply_scope=supply['decision'],external_usd=0,total_tokens=1024,output_token_limit=2,max_concurrent_models=3,
        source_limits=dict(fixed=640,free='natural'),prior_1p5_peak_working_set_per_server_bytes=cost['large_peak_per_server_working_set_bytes'],
        prior_1p5_actual_cpu_seconds=cost['large_native_server_cpu_seconds'],actual_035_1p5_inference_count=0,
        historical_1p5_inputs_matching_035=288,distinct_035_prompts_tokenized=matched['unique_prompts'],
        available_path='A different model under a new isolated registration remains a separate research object. Neither the historical 033 output nor 035 tokenizer replay constitutes 035 inference or a primary gate result.')
    amendments={
        'TRIAL-I-MODEL':('PARTIAL_MODEL_AND_EXTERNAL_HOST','Local 0.5B and separately qualified-for-research 1.5B assets were physically rehashed. The 035 projected 1.5B request bodies matched 033 at all 288 keys. The two runs retain distinct attribution.',
            'A newly registered weight/host experiment remains feasible. Existing native 1.5B results cannot be reassigned to 035 or a managed host.',
            ['projected_035_1p5','separately_registered_1p5','separately_measured_resources','admitted_weight']),
        'TRIAL-I-EVALUATION':('MEASURED_FAIL','036 fixed and free original scores are 34 versus 38 out of 72. Both lower limits are -13.89 points. Its new holdout also missed both noninferiority margins.',
            'No additional untried GGUF belongs to the existing 030/035 model registration. Separately justified product remediation and new research designs remain possible.',
            ['qualification_030','qualification_035','qualification_036','original_036','new_blind_036','outcome_036']),
        'CHECK-P02':('PARTIAL_WITH_VERIFIED_LOCAL_WITHDRAWAL','On the 036 ordinary source-to-model route 34 initial grants delivered and 7 exceeded budget. All 41 subsequent withdrawals produced zero authorized receiver and native model sends.',
            'This source/receiver decision is covered. Retain earlier subscriber-specific evidence; remaining prescribed channels and independent specialist controls need their own evidence.',
            ['withdrawal_036','historical_036']),
        'W12-A02':('PARTIAL_WITH_VERIFIED_LEGACY_PREVIEW','Two separate 034 service processes read and previewed the legitimate v1 object. All four physical opens were read-only, every stored byte remained unchanged, and zero migrations were committed.',
            'The ordinary legal read-only preview is covered on 034. Full N still requires the original independent specialist and corroborating I/O evidence.',
            ['source_034','legacy_034']),
    }
    nodes={}
    for node,earlier in old['nodes'].items():
        for p in earlier['supporting_reports']:checked(p)
        state=snapshot['nodes'][node]['state']
        assert state=='PARTIAL_EVIDENCE'
        record=dict(ledger_state_at_capture=state,original_acceptance=earlier['original_acceptance'],
            prior_evidence=earlier['supporting_reports'],prior_observation=earlier['observed'],remaining=earlier['still_required'],
            external_condition=earlier['external_inputs'],local_work=earlier['local_work'],new_evidence=[])
        if node in amendments:
            category,updated,local,names=amendments[node]
            record.update(classification=category,new_observation=updated,local_work=local,new_evidence=[links[k] for k in names])
        else:
            record.update(classification=earlier['condition'],new_observation='The reviewed 034–036 native choice or source evidence does not provide a new observation under this node’s original operation and subject.')
        nodes[node]=record
    return immutable(BASE/'remediation-036/review/open-node-inventory.json',dict(program=ref(SELF),ledger_at_capture=ledger,
        formal_reference_at_capture=snapshot['reference_candidate'],open_at_capture=snapshot['measured_open'],ready_at_capture=snapshot['ready'],
        baseline_dag=old['baseline_dag'],previous_inventory=prior,reviewed_candidate=original['candidate'],models=models,
        newly_verified_ordinary_subscopes=[dict(node='W12-A02',candidate=preview['candidate'],subscope='Authorized legacy v1 cold read and read-only v2 preview',result='PASS',formal=links['source_034']),
            dict(node='CHECK-P02',candidate=hist['candidate'],subscope='ContextService authorization withdrawal and absence of receiver/model sends',result='PASS',formal=links['withdrawal_036'])],
        nodes=nodes,linked_reports=links,qualification_scope='Bounded ledger snapshot. Newly reviewed evidence contributes specific measured subscopes. All eight full-node criteria retain a measured failure, a missing required subscope, or a concrete independent environment/material requirement.'))


if __name__=='__main__':print(verify())
