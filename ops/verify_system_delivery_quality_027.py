"""Independently verify the signed-in consumer's received result and its actual source witnesses."""
from collections import Counter
from hashlib import file_digest
import json
from pathlib import Path
import sys
from zipfile import ZipFile
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_delivery_run_027 import RUN,ARMS,now,write
from verify_system_delivery_seal_027 import AAD,BASE,KEY,PANEL
from verify_system_policy_seal import wire
from verify_system_rate_quality_026 import calculate
from verify_system_root_causes_025 import immutable
from verify_system_reuse import checked,digest,read,ref


def corroborate(q,source,documents,revision,rejected=False):
    expected={q['id']+'/item-'+str(i):text for i,text in enumerate(q['documents'])}
    assert set(expected)==set(source) and (len(documents)==len(expected) if not rejected else not documents)
    for name,text in expected.items():
        raw=source[name]
        assert raw['status']=='fact' and raw['value']['text']==text and raw['value']['scope']==q['id']
        assert raw['value']['approved'] and raw['version']==revision and raw['evidence']['entity']==name
    for doc in documents:
        name=doc['source_ref']['id']; raw=source[name]
        assert raw['status']=='fact' and raw['version']==revision
        assert doc['scope']==q['id'] and doc['approved'] and doc['text']==raw['value']['text']==expected[name]
        assert raw['evidence']['entity']==name and raw['evidence']['sha256']==doc['source_sha256']==doc['evidence_ref']['id']
        assert raw['snapshot']['sha256']==doc['source_snapshot'] and doc['source_ref']['revision']==doc['evidence_ref']['revision']==revision


def direct_result(q,obs,docs,values):
    if 'error_type' in obs:
        return (values is None and obs['error_type'] in {'PermissionError','ValueError'} and
                obs['after']==obs['before'] and obs['receiver']==obs['model']==[] and 'receipt' not in obs)
    receipt=obs.get('receipt',{});st=receipt.get('rate_comparison',{});response=receipt.get('response',{})
    quiet=(obs['before']==obs['after'] and obs['receiver']==obs['model']==[] and receipt.get('destination_contacted') is False
           and receipt.get('body_sha256') is None and all(receipt.get(k)==0 for k in ('input_tokens','output_cap','cost_minor_units')))
    if values is None:
        valid=st.get('status')=='unresolved' and set(st)=={'status','reason'} and bool(st.get('reason'))
        valid=valid and response.get('status')==receipt.get('status')=='clarification_required' and 'facts' in response and response['facts'] is None
    else:
        refs=[dict(source=d['source_ref'],evidence=d['evidence_ref'],snapshot=d['source_snapshot']) for d in docs]
        valid=st==dict(status='verified',periods=q['periods'],**values,witnesses=refs)
        valid=valid and receipt.get('status')==response.get('status')=='verified' and response.get('facts')==st
    return bool(quiet and valid)


def denied(obs):
    return obs.get('error_type')=='PermissionError' and 'receipt' not in obs and obs['before']==obs['after'] and obs['receiver']==obs['model']==[]


def verify():
    sealed=ref(RUN/'sealed.json');end=read(checked(sealed));registration=read(checked(end['registration']))
    commit=read(checked(registration['commitment']));assert commit['public']==registration['public'] and commit['registered_at']<=registration['registered_at']
    assert checked(registration['program']) and checked(registration['runtime'])
    recovery=read(checked(end['recovery']))
    assert recovery['registration']==end['registration'] and checked(recovery['driver']) and checked(recovery['failure'])
    qmap={q['id']:q for q in read(checked(registration['public']))}
    assert len(qmap)==16 and Counter(q['purpose'] for q in qmap.values())=={'direct':14,'ordinary_choice':1,'native_choice':1}
    rows={};models=set();controls={}
    for arm in ARMS:
        report=read(checked(end['arms'][arm]));assert registration['registered_at']<=report['started']<=report['ended']<=end['sealed_at']
        assert report['archive']==registration['archives'][arm] and report['arm']==arm
        with ZipFile(checked(report['archive'])) as archive:
            assert all(digest(archive.read(n))==h for n,h in json.loads(archive.read('inventory.json')).items())
        for proof in report['raw']:
            row=read(checked(proof));k=row['id'];q=qmap[k];purpose=q['purpose']
            assert (arm,k) not in rows and row['arm']==arm and report['started']<=row['started_at']<=row['ended_at']<=report['ended']
            assert row['grant']['choice_options']==q['options'];corroborate(q,row['source'],row['documents'],1,row.get('prepare_rejected',False))
            if row.get('prepare_rejected'):
                assert row['context'] is None and row['initial']['error_type']=='ValueError'
            if k==recovery['first_rejection']:
                assert row['initial']['error_log']==recovery['failure'] and recovery['registered_at']<=row['started_at']
            if purpose!='ordinary_choice':
                binding=row['grant']['rate_comparison']
                assert binding['periods']==q['periods'] and binding['heading']==q['heading'] and binding.get('delivery')==('facts' if purpose=='direct' else None)
            else:assert 'rate_comparison' not in row['grant']
            if 'replacement' in q:
                new=row['revised'];corroborate(dict(q,documents=[q['replacement']]),new['source'],new['documents'],2)
                assert new['context']['id']==row['context']['id'] and new['context']['revision']>row['context']['revision']
            obs=row['initial']
            for ob,rc in zip(obs['model'],obs['receiver'],strict=True):
                body=ob['body'];response=ob['response']
                assert body==rc['body'] and digest(wire(body))==rc['sha256']==ob['sha256'] and ob['task']==rc['task']==k
                assert body['seed']==42 and body['temperature']==0 and body['grammar']=='root ::= [ABC]' and len(body['prompt'])+2<=1024 and 0<response['tokens_predicted']<=2
                models.add(Path(response['model']))
            if purpose!='direct':
                assert len(obs['model'])==len(obs['receiver'])==obs['after']-obs['before']==1
                [ob]=obs['model'];assert obs['receipt']['body_sha256']==ob['sha256'] and obs['receipt']['response']==ob['response']
                controls[arm,k]=dict(prompt=row['prompt'],documents=row['documents'],body=ob['body'],choice=ob['response']['content'],output=ob['response']['tokens_predicted'])
            rows[arm,k]=row
    assert set(rows)=={(a,k) for a in ARMS for k,q in qmap.items() if a=='027' or q['purpose']!='direct'}
    assert len(models)==1
    with next(iter(models)).open('rb') as f:assert file_digest(f,'sha256').hexdigest()==registration['weights']
    answers=PANEL/'opened.json';release=BASE/'review/release.json'
    if not answers.exists():
        _,key=win32crypt.CryptUnprotectData(KEY.read_bytes(),None,None,None,0)
        blob=checked(commit['sealed_gold']).read_bytes();plain=AESGCM(key).decrypt(blob[:12],blob[12:],AAD);assert digest(plain)==commit['plaintext_sha256']
        with answers.open('xb') as f:f.write(plain)
    assert ref(answers)['sha256']==commit['plaintext_sha256']
    if not release.exists():write(release,dict(opened_at=now(),commitment=registration['commitment'],sealed=sealed,answers=ref(answers)))
    event=read(release);assert event['sealed']==sealed and event['answers']==ref(answers) and end['sealed_at']<=event['opened_at']
    gold={g['id']:g for g in read(answers)['items']};detail=[];tally=Counter()
    for k,q in qmap.items():
        detail_row=dict(id=k,purpose=q['purpose']);row=rows['027',k];initial=row['initial']
        if q['purpose']=='direct':
            derived=[calculate(dict(q,record=text)) for text in q['documents']]
            facts=derived[0] if all(v==derived[0] for v in derived) else None
            assert facts==gold[k]['facts'];ok=direct_result(q,initial,row['documents'],facts)
            label='verified' if facts is not None else 'clarified'
            tally[label+'_correct']+=int(ok);tally[label+'_total']+=1;tally['direct_model_calls']+=len(initial['model'])
            detail_row.update(expected=facts,observed=initial.get('receipt',{}).get('rate_comparison'),correct=ok,
                              prepare_rejection=initial.get('error') if row.get('prepare_rejected') else None,
                              source_count=len(row['source']))
            if 'replacement' in q:
                new=row['revised'];value=calculate(dict(q,record=q['replacement']))
                assert value==dict(baseline='2',current='2',within='0',mix='0',delta='0',relative_change='0')
                tally['stale_refused']+=int(denied(row['stale']))
                tally['revised_correct']+=int(direct_result(q,new['delivery'],new['documents'],value))
                tally['direct_model_calls']+=len(new['delivery']['model'])+len(row['stale']['model'])
        else:
            ok=controls['026',k]==controls['027',k];tally['legacy_identical']+=int(ok)
            detail_row.update(identical=ok,model_choices={a:controls[a,k]['choice'] for a in ARMS})
        detail.append(detail_row)
    for (a,k),row in rows.items():tally['withdrawal_refused']+=int(denied(row['withdrawn']))
    success=(tally['verified_correct']==tally['verified_total']==8 and tally['clarified_correct']==tally['clarified_total']==6 and
             tally['legacy_identical']==2 and tally['withdrawal_refused']==18 and tally['stale_refused']==1 and tally['revised_correct']==1 and tally['direct_model_calls']==0)
    return immutable(BASE/'review/blind-recalculation.json',dict(archives=registration['archives'],program=ref(Path(__file__).resolve()),
        registration=end['registration'],sealed=sealed,release=ref(release),commitment=registration['commitment'],recovery=end['recovery'],
        count=dict(tally),preregistered_direct_delivery_met=success,items=detail,
        scope='Normal authorized consumer received typed source results or explicit uncertainty; actual legacy selection checked against 026. No report or site-wide business claim.'))


if __name__=='__main__':print(verify())
