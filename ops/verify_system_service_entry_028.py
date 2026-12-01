"""Compare 028 against original 027 outcomes and reopen both independently authorized source witnesses."""
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_service_entry_027 import digest, independent_rates, subject
from verify_system_acceptance_common import ROOT, OUT, checked, classify, read, ref, save
from verify_system_observed import connection


def verify():
    directory=OUT.parent/'remediation-028/service-entrypoint/run-001'
    reg,end=ref(directory/'protocol.json'),ref(directory/'end.json')
    protocol,execution=read(checked(reg)),read(checked(end))
    old=subject('027')
    assert protocol['parent']==old['protocol']['candidate'] and protocol['comparator']==old['execution']
    assert protocol['candidate']==ref(OUT.parent/'release-028/candidate/EAIEF-REF.zip')
    assert execution['registration']==reg and execution['code']==0
    assert protocol['registered_at']<=execution['started_at']<=execution['ended_at']
    for source in [protocol['runner'],protocol['original_driver'],*execution['raw']]:
        checked(source)
    original=read(directory/'original/observations.json')
    previous=read(checked(old['record']))
    assert original['revoked']==previous['revoked'] and original['tenant_can_write_grant'] is False
    cases={r['case']:r for r in original['observations']}
    assert len(cases)==len(previous['observations'])==7
    for prior in previous['observations']:
        r=cases[prior['case']]
        assert (r['reopened'],r['source'],r['prompt'])==(prior['reopened'],prior['source'],prior['prompt'])
        assert r['arrivals']==prior['arrivals']
        if r['arrivals']:
            [raw]=r['arrivals']
            assert raw['sha256']==digest(raw['body'])==r['receipt']['body_sha256'] and len(raw['body']['prompt'])==r['receipt']['input_tokens']
            assert r['receipt']['response']['content']==prior['receipt']['response']['content']
        else:
            assert r['receipt']==prior['receipt']
    samples=read(directory/'multiple/observations.json')
    scores={}
    assert len({r['case'] for r in samples})==len(samples)==5
    with connection(directory/'multiple/contexts.sqlite') as db:
        assert db.execute('pragma integrity_check').fetchone()==('ok',)
        for r in samples:
            task=r['case']
            result=r['result']
            assert r['arrivals']==0
            scores[task]=result['status']
            stored=db.execute('select tenant,package from contexts where task=?',(task,)).fetchall()
            if task in ('ordinary-duplicate','hard-missing'):
                assert not stored and r['reference'] is None and result=={'status':'rejected','reason':'missing_conflicting_or_unverified'}
                continue
            [(tenant,body)]=stored
            package=json.loads(body)
            assert tenant==package['tenant']=='site_east'
            assert result['destination_contacted'] is False and result['input_tokens']==result['cost_minor_units']==0
            refs=package['information_refs']
            assert len({item['id'] for item in refs})==len(r['panels'])==2
            evidence=[]
            tables=[]
            for index,panel in enumerate(r['panels']):
                source=refs[index]
                assert source==dict(tenant=tenant,kind='information',id=task+'/item-'+str(index),revision=1)
                value=dict(tenant=tenant,scope=task,kind='value',text=panel,unit='units/hour',root=f'producer-{index}',
                           known=1,valid_from=0,valid_until=99,approved=True)
                key=digest(dict(tenant=tenant,source='file',id=source['id'],field='item',value=value,
                                version=1,known=1,valid_from=0,valid_until=2**52,active=True))
                ref_e=package['evidence_refs'][index]
                assert ref_e==dict(kind='evidence',tenant=tenant,revision=1,id=key)
                ev=package['snapshot_vector'][index]
                assert ev['source_id']==source['id'] and ev['version']=='1'
                evidence.append(dict(source=source,evidence=ref_e,snapshot=ev['watermark']))
                prefix=old['protocol']['fixture']['heading']+' '
                tables.append(json.loads(panel[len(prefix):]) if panel.startswith(prefix) else None)
            if task=='agreed':
                assert tables[0]==tables[1] and result['response']['facts']==result['rate_comparison']
                facts=result['rate_comparison']
                assert facts['witnesses']==evidence and result['status']=='verified'
                oracle=independent_rates(tables[0],old['protocol']['fixture']['periods'])
                assert all(Fraction(facts[k])==v for k,v in oracle.items())
            else:
                assert tables[0]!=tables[1] and result['status']=='clarification_required'
                assert result['response']['facts'] is None and result['rate_comparison']['status']=='unresolved'
    findings=dict(program=ref(Path(__file__).resolve()),candidate=protocol['candidate'],parent=protocol['parent'],
                  original_cases=list(cases),original_withdrawal=original['revoked'],extra_cases=scores,
                  observation=ref(directory/'multiple/observations.json'),comparator=old['record'],
                  original=ref(directory/'original/observations.json'))
    output=OUT.parent/'remediation-028/review/service-entrypoint.json'
    output.parent.mkdir(parents=True,exist_ok=True)
    if output.exists():
        assert read(output)==findings
    else:
        with output.open('x',encoding='utf-8') as stream:
            json.dump(findings,stream,ensure_ascii=False,indent=2)
    proof=ref(output)
    nodes={}
    graph={n['id']:n for n in read(ROOT/'baseline-revisions/CR-F2-005/dispatch/dag.json')['nodes']}
    for node in ('TRIAL-I-MODEL','TRIAL-I-EVALUATION'):
        classify(nodes,graph,node,'PARTIAL','Reopened seven original 027 public-service outcomes and post-revocation denial, including real native sends on both ordinary model contracts. Five additional cases cover independent source agreement, conflict, missing table, and retained ordinary hard-atom cardinality. Broader signed tasks have separate criteria.',proof)
    return save('context-service-028',dict(revision='CR-F2-005',candidate_sha256=read(ROOT/'baseline-revisions/CR-F2-005/manifest.json')['candidate_sha256'],
        registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=protocol['candidate'],dataset=reg,runner=protocol['runner'],raw=[proof,old['record'],*execution['raw']],
                         registered_at=protocol['registered_at'],started_at=execution['started_at'],ended_at=execution['ended_at'],
                         window_sources=[reg,end],data_origin='SYNTHETIC',isolation='Fresh candidate, scoped source, separate local native GGUF receiver and synthetic tenants.')))


if __name__=='__main__':
    print(verify())
