"""Independently reconcile the 026 and 027 public-service receipts with raw sends and stored source versions."""
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT, OUT, checked, classify, ref, read, save
from verify_system_observed import connection


def digest(value):
    return sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def independent_rates(rows, periods):
    values = {p:{} for p in periods}
    for period, group, numerator, denominator, displayed in rows:
        assert group not in values[period] and Fraction(numerator,denominator)==displayed
        values[period][group] = (numerator,denominator)
    before, after = [values[p] for p in periods]
    assert set(before)==set(after)
    def means(data):
        return Fraction(sum(v[0] for v in data.values()),sum(v[1] for v in data.values()))
    r0, r1 = means(before), means(after)
    new_weight=sum(v[1] for v in after.values())
    old_at_new_mix=sum(Fraction(after[g][1],new_weight)*Fraction(*before[g]) for g in before)
    return dict(baseline=r0,current=r1,within=r1-old_at_new_mix,mix=old_at_new_mix-r0,delta=r1-r0,relative_change=(r1-r0)/r0)


def subject(release):
    folder=OUT.parent/'remediation-027/service-entrypoint'/release/'run-001'
    reg,end=ref(folder/'protocol.json'),ref(folder/'end.json')
    p,e=read(checked(reg)),read(checked(end))
    assert p['candidate']==ref(OUT.parent/f'release-{release}/candidate/EAIEF-REF.zip')
    assert e['registration']==reg and e['code']==0 and p['registered_at']<=e['start']<=e['end']
    for link in [p['candidate'],p['runner'],*e['raw']]:
        checked(link)
    raw=read(folder/'observations.json')
    assert raw['tenant_login']=='site_east' and raw['tenant_can_write_grant'] is False
    assert raw['revoked']['new_arrivals']==0 and raw['revoked']['reason']
    rows={r['case']:r for r in raw['observations']}
    assert set(rows)==set(p['cases'])-{'revoked'} and len(rows)==7
    outcomes={}
    with connection(folder/'contexts.sqlite') as db:
        assert db.execute('pragma integrity_check').fetchone()==('ok',)
        for name,row in rows.items():
            handle=row['reference']
            [entry]=db.execute('select package from contexts where tenant=? and id=? and revision=?',
                               (handle['tenant'],handle['id'],handle['revision'])).fetchall()
            packet=json.loads(entry[0])
            owner='site_east'
            [source],[evidence],[snapshot]=packet['information_refs'],packet['evidence_refs'],packet['snapshot_vector']
            assert source==dict(kind='information',tenant=owner,id=name+'/item-0',revision=1)
            assert snapshot['source_id']==source['id'] and snapshot['version']=='1'
            payload=dict(tenant=owner,scope=name,kind='value',text=row['source'],unit='units/hour',root='ledger/'+name,
                         known=1,valid_from=0,valid_until=99,approved=True)
            source_body=dict(tenant=owner,source='file',id=source['id'],field='item',value=payload,
                             version=1,known=1,valid_from=0,valid_until=2**52,active=True)
            assert evidence==dict(kind='evidence',tenant=owner,id=digest(source_body),revision=1)
            receipt=row['receipt']
            calls=row['arrivals']
            if calls:
                [call]=calls
                assert call['task']==name and call['strategy']=='full'
                assert call['sha256']==digest(call['body'])==receipt['body_sha256']
                assert receipt['input_tokens']==len(call['body']['prompt']) and receipt['output_cap']==call['body']['n_predict']
                assert receipt['response']['tokens_predicted'] > 0 and receipt['response']['content'] in ('A','B','C')
            else:
                assert receipt['body_sha256'] is None and receipt['destination_contacted'] is False
                assert receipt['input_tokens']==receipt['output_cap']==receipt['cost_minor_units']==0
            if name in ('complete','legacy-comparison'):
                facts=row['reopened']
                inputs=p['fixture'];table=json.loads(row['source'][len(inputs['heading'])+1:])
                assert table==inputs['rows']
                assert facts['status']=='verified' and facts['periods']==inputs['periods']
                assert {k: Fraction(facts[k]) for k in independent_rates(table,facts['periods'])}==independent_rates(table,facts['periods'])
                assert facts['witnesses']==[dict(source=source,evidence=evidence,snapshot=snapshot['watermark'])]
                if name=='complete' and release=='027':
                    assert receipt['response']['facts']==receipt['rate_comparison']==facts and receipt['status']=='verified' and not calls
                else:
                    assert len(calls)==1
            elif name=='ordinary':
                assert row['reopened'] is None and len(calls)==1 and 'rate_comparison' not in receipt
            else:
                assert row['reopened']['status']=='unresolved'
                if release=='027':
                    assert not calls and receipt['response']['facts'] is None and receipt['status']=='clarification_required'
                    assert set(receipt['rate_comparison'])=={'status','reason'}
                else:
                    assert len(calls)==1
            outcomes[name]=dict(status=receipt.get('status','model_response'),arrivals=len(calls),input_tokens=receipt['input_tokens'],
                                response=receipt['response']['content'],reopened=(row['reopened'] or {}).get('status'))
    return dict(protocol=p,run=e,registration=reg,execution=end,observations=outcomes,record=ref(folder/'observations.json'),
                blocked_after_withdrawal=True)


def verify():
    old,new=subject('026'),subject('027')
    for case in ('ordinary','legacy-comparison'):
        assert old['observations'][case]==new['observations'][case]
    assert read(OUT.parent/'release-027/impact.json')['parent']==old['protocol']['candidate']
    result=dict(program=ref(Path(__file__).resolve()),candidate_026=old['protocol']['candidate'],candidate_027=new['protocol']['candidate'],
                results={'026':old['observations'],'027':new['observations']},sources=[old['record'],new['record']],
                source_check='Reconstructed each source evidence digest, bound its tenant/revision and snapshot to stored SQLite ContextPackage, and recomputed all six numeric facts by counterfactual weighting.',
                scope='Explicit trusted rate facts and preexisting choice paths through ContextService. This trial does not score, approve, or execute a work order.')
    folder=OUT.parent/'remediation-027/review'
    folder.mkdir(parents=True,exist_ok=True)
    path=folder/'service-entrypoint.json'
    if path.exists():
        assert read(path)==result
    else:
        with path.open('x',encoding='utf-8') as stream:
            json.dump(result,stream,ensure_ascii=False,indent=2)
    proof=ref(path)
    nodes={}
    graph={n['id']:n for n in read(ROOT/'baseline-revisions/CR-F2-005/dispatch/dag.json')['nodes']}
    classify(nodes,graph,'TRIAL-I-MODEL','PARTIAL','Local original rate-choice and ordinary native model receipts: scoped source configuration, real tokenized delivery, raw receipt and usage match. Approved direct facts and four unresolved rate cases made zero model calls; other account and host qualification is outside this trial.',proof)
    classify(nodes,graph,'TRIAL-I-EVALUATION','PARTIAL','Direct service evidence and original numeric inputs independently reconciled across sealed versions. Numeric facts, safe clarification, source witnesses and ordinary choice paths agree with their individual oracles. The complete benchmark population and original business actions have separate obligations.',proof)
    candidate=new['protocol']['candidate']
    return save('context-service-027',dict(revision='CR-F2-005',
        candidate_sha256=read(ROOT/'baseline-revisions/CR-F2-005/manifest.json')['candidate_sha256'],
        registration=new['registration'],execution=new['execution'],recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        comparison=old['protocol']['candidate'],run_binding=dict(candidate=candidate,dataset=new['registration'],runner=new['protocol']['runner'],
        registered_at=new['protocol']['registered_at'],started_at=new['run']['start'],ended_at=new['run']['end'],
        raw=[proof,*new['run']['raw'],old['registration'],old['execution'],*old['run']['raw']],
        window_sources=[new['registration'],new['execution']],data_origin='SYNTHETIC',
        isolation='Fresh reference candidate installation, scoped source administrator and tenant client, protected local database, and loopback GGUF receiver.')))


if __name__=='__main__':
    print(verify())
