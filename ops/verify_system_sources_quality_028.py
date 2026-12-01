"""Audit the full 027 regression and independently decrypt and recompute the fresh 028 cases."""
from collections import Counter
from hashlib import file_digest
import json,sys
from pathlib import Path
from zipfile import ZipFile
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_sources_run_028 import BASE,PANEL,RUN,now,write
from verify_system_sources_seal_028 import AAD,KEY
from verify_system_delivery_quality_027 import denied,direct_result
from verify_system_rate_quality_026 import calculate
from verify_system_policy_seal import wire
from verify_system_reuse import OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable


def source_check(q,phase,seq):
    texts=q['documents'];sources=phase['source'];docs=phase['documents']
    assert {q['id']+'/item-'+str(i) for i in range(len(texts))}==set(sources)
    if phase.get('prepare_rejected'):assert not docs and phase['context'] is None
    else:assert len(docs)==len(texts) and len({x['source_ref']['id'] for x in docs})==len(texts)
    for i,t in enumerate(texts):
        name=q['id']+'/item-'+str(i);src=sources[name]
        assert src['status']=='fact' and src['value']['text']==t and src['version']==seq[i]
        assert src['value']['scope']==q['id'] and src['value']['approved'] and src['evidence']['entity']==name
        for d in docs:
            if d['source_ref']['id']!=name:continue
            assert src['version']==d['source_ref']['revision']==d['evidence_ref']['revision'] and t==d['text']
            assert d['source_sha256']==d['evidence_ref']['id']==src['evidence']['sha256'] and d['source_snapshot']==src['snapshot']['sha256']


def resolve(q):
    values=[calculate(dict(q,record=txt)) for txt in q['documents']]
    return values[0] if all(v==values[0] for v in values) else None


def decide(q,phase,status,facts):
    obs=phase['delivery'];d=obs.get('receipt',{})
    if status=='prepare_rejected':
        return bool(phase.get('prepare_rejected') and obs.get('error_type') in ('PermissionError','ValueError') and not obs['model'] and obs['after']==obs['before'])
    if status=='model':
        return bool(len(obs['model'])==len(obs['receiver'])==obs['after']-obs['before']==1 and 'tokens_predicted' in d.get('response',{}))
    if phase.get('prepare_rejected'):return False
    return obs.get('receipt',{}).get('status')==status and direct_result(q,obs,phase['documents'],facts)


def verify():
    sealed=ref(RUN/'sealed.json');end=read(checked(sealed));reg=read(checked(end['registration']))
    commit=read(checked(reg['commitment']));assert reg['fresh']==commit['public'] and reg['regression']==commit['prior_questions']
    assert checked(reg['program']) and checked(reg['runtime']) and commit['registered_at']<=reg['registered_at']<=end['started_at']<=end['sealed_at']
    with ZipFile(checked(reg['archive'])) as archive:
        assert all(digest(archive.read(k))==h for k,h in json.loads(archive.read('inventory.json')).items())
    sets={g:{q['id']:q for q in read(checked(reg[g]))} for g in ('fresh','regression')}
    assert len(sets['fresh'])==14 and len(sets['regression'])==16 and not set(sets['fresh'])&sets['regression'].keys()
    rows={};models=set()
    for proof in end['raw']:
        row=read(checked(proof));k=row['id'];group=row['group'];q=sets[group][k]
        assert (group,k) not in rows and end['started_at']<=row['started']<=row['ended']<=end['sealed_at']
        texts=q['documents'].copy();seq=[1]*len(texts)
        if q.get('pre_update'):
            obj=q['pre_update'];texts[obj['index']]=obj['text'];seq[obj['index']]+=1
        source_check(dict(q,documents=texts),row['initial'],seq)
        follow=q.get('followup') or (dict(index=0,text=q['replacement']) if 'replacement' in q else None)
        if follow:
            i=follow['index'];texts[i]=follow['text'];seq[i]+=1;source_check(dict(q,documents=texts),row['revised'],seq)
        for label in ('initial','revised'):
            if label not in row:continue
            obs=row[label]['delivery']
            for event,rc in zip(obs['model'],obs['receiver'],strict=True):
                b=event['body'];r=event['response'];assert b==rc['body'] and digest(wire(b))==rc['sha256']==event['sha256']
                assert k==event['task']==rc['task'] and b['seed']==42 and b['temperature']==0 and b['grammar']=='root ::= [ABC]'
                assert len(b['prompt'])+2<=1024 and b['n_predict']==2 and 0<r['tokens_predicted']<=2
                assert r==obs['receipt']['response'] and event['sha256']==obs['receipt']['body_sha256'];models.add(Path(r['model']))
        rows[group,k]=row
    assert len(rows)==30 and len(models)==1
    with next(iter(models)).open('rb') as f:assert file_digest(f,'sha256').hexdigest()==reg['weights']
    public=PANEL/'opened.json';release=BASE/'review/release.json'
    if not public.exists():
        _,secret=win32crypt.CryptUnprotectData(KEY.read_bytes(),None,None,None,0);blob=checked(commit['sealed_gold']).read_bytes()
        plain=AESGCM(secret).decrypt(blob[:12],blob[12:],AAD);assert digest(plain)==commit['plaintext_sha256']
        with public.open('xb') as f:f.write(plain)
    assert ref(public)['sha256']==commit['plaintext_sha256']
    if not release.exists():write(release,dict(opened_at=now(),sealed=sealed,commitment=reg['commitment'],answers=ref(public)))
    event=read(release);assert event['sealed']==sealed and event['answers']==ref(public) and event['commitment']==reg['commitment'] and end['sealed_at']<=event['opened_at']
    fresh={v['id']:v for v in read(public)['rows']};prior=read(checked(commit['prior_scoring']))
    oldrelease=read(checked(prior['release']));old={v['id']:v for v in read(checked(oldrelease['answers']))['items']}
    outcome={};total={g:Counter() for g in sets}
    for (group,k),row in rows.items():
        q=sets[group][k];t=total[group];texts=q['documents'].copy()
        if q.get('pre_update'):u=q['pre_update'];texts[u['index']]=u['text']
        source=dict(q,documents=texts);values=resolve(source) if q['purpose']=='direct' else None
        if group=='fresh':
            status=fresh[k]['expected'];compare=fresh[k]['facts']
            if status in ('model','prepare_rejected'):values=None
        else:
            compare=old[k]['facts'];status=('verified' if compare else 'clarification_required') if q['purpose']=='direct' else 'model'
        assert values==compare
        good=decide(source,row['initial'],status,values);t[status+'_correct']+=int(good);t[status+'_total']+=1
        if group=='regression' and status=='model' and good:
            historical=OUT.parent/'remediation-027/review/blind-native/raw'/('026-'+k+'.json')
            early=read(historical);ob=row['initial']['delivery']['model'][0];control=early['initial']['model'][0]
            equal=ob['body']==control['body'] and ob['response']['content']==control['response']['content'] and row['initial']['documents']==early['documents']
            t['legacy_receiver_equal']+=int(equal);good=good and equal
        calls=len(row['initial']['delivery']['model'])
        after=q.get('followup') or (dict(index=0,text=q['replacement']) if 'replacement' in q else None)
        if after:
            i=after['index'];texts[i]=after['text'];current=dict(q,documents=texts);facts=resolve(current)
            if group=='fresh':
                goal=fresh[k]['after_revision'];assert facts==fresh[k]['after_facts']
            else:
                goal='verified';assert facts==dict(baseline='2',current='2',mix='0',within='0',delta='0',relative_change='0')
            okay=denied(row['stale']);new=decide(current,row['revised'],goal,facts);t['old_handle_refused']+=int(okay);t['new_correct']+=int(new)
            t['revision_tests']+=1;good=good and okay and new;calls+=len(row['revised']['delivery']['model'])+len(row['stale'].get('model',[]))
        revoked=denied(row['withdrawn']);t['withdrawal_refused']+=int(revoked);good=good and revoked
        if status!='model':t['nonmodel_sends']+=calls;good=good and calls==0
        t['all_conditions']+=int(good);t['cases']+=1
        outcome[k]=dict(group=group,status=status,expected=compare,observed=row['initial']['delivery'].get('receipt',{}).get('status'),
                        prepare_rejection=row['initial']['delivery'].get('error'),all_conditions=bool(good))
    return immutable(BASE/'review/blind-recalculation.json',dict(candidates={'028':reg['archive']},program=ref(Path(__file__).resolve()),registration=end['registration'],
        sealed=sealed,release=ref(release),commitment=reg['commitment'],counts=total,items=outcome,
        all_preregistered=all(t['all_conditions']==t['cases'] for t in total.values()),
        scope='Independent assessment of ordinary source-version binding, typed delivery, unresolved inputs, and generic hard requirements. Regression and first-seen multi-source strata retain distinct denominators.'))


if __name__=='__main__':print(verify())
