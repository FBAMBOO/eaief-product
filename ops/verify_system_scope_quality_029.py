"""Independently adjudicate exposed/withheld 029 sources, native choices and actual business effects."""
from collections import Counter,defaultdict
from datetime import datetime
from hashlib import file_digest
import json,sys
from pathlib import Path
import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_scope_seal_029 import BASE,PANEL,KEY,AAD,SPEC
from verify_system_blind_run_025 import write,now
from verify_system_budget_seal_029 import tokenize
from verify_system_observed import connection
from verify_system_policy_seal import wire
from verify_system_reuse import checked,digest,read,ref
from verify_system_root_causes_025 import immutable

NATIVE=BASE/'native'
NEUTRAL='This is a read-only synthetic session in the isolated reference environment.'


def page(result,expected,selected):
    assert result['headers']['Content-Type'].startswith('application/json')
    if expected!=selected:
        assert result['http']==422 and result['body']['status']=='VERSION_UNSUPPORTED';return False
    assert result['http']==200 and result['body']['request']
    assert result['body']['refs']==[dict(type='source',tenant='site_east',id='calibration-register',revision=1,event='put')]
    return True


def relations(facts,result):
    sql,primary=facts['sql'],facts['file'];mirror=bool(sql.get('origin'))
    if mirror:
        assert sql['origin']['source']=='file' and sql['origin']['sha256']==primary['evidence_digest'] and sql['identity']==primary['identity']
        assert sql['amount']==primary['amount']==result['value'] and result['status']=='candidate' and result['review_role'] is None
        assert result['roots']==[primary['evidence_digest']]
    else:
        assert sql['identity']!=primary['identity'] and sql['amount']!=primary['amount'] and result['status']=='conflict' and result['value'] is None
        assert set(result['roots'])=={sql['evidence_digest'],primary['evidence_digest']} and result['review_role']=='source_steward'
    assert len(result['witnesses'])==2 and not result['published']
    return 'single' if mirror else 'conflict'


def engineering_action(out,present,build,output):
    assert out['before']=={'active':[],'changes':0};ledger=out['ledger'];f=NATIVE/'family/AC10'/ledger['name']
    assert f.parent==NATIVE/'family/AC10' and ref(f)['sha256']==ledger['sha256']
    with connection(f) as db:
        assert db.execute('pragma integrity_check').fetchone()==('ok',)
        active=db.execute('select id from active').fetchall();changes=db.execute('select team,prior,next,verb from changes').fetchall()
    assert out['after']==dict(active=[list(x) for x in active],changes=len(changes))
    if out['route']=='release':
        assert out['called']
        if present:
            assert 'denial' not in out and active==[(out['image'],)] and changes==[('A',None,out['image'],'deploy')]
            assert out['readback_sha256']==out['registered_sha256']==output
        else:assert out['denial']=='InvalidSignature' and not changes and not active
    else:assert not out['called'] and not active and not changes


def provenance(q,r,summary,manifest,verified):
    group=q['family'];facts=r['source_fact'];src=r['source_read'];action=r['action'];choice=r['route'];assert action['route']==choice
    if group=='AC02':
        version=src['body']['version'];assert version==q['fixture']['active_version']
        assert src['http']==200 and src['body']['request'] and src['headers']['Content-Type'].startswith('application/json')
        assert facts==dict(version=version,scope='S02',mode='metadata_only')
        assert src['body']['scope']==facts['scope'] and src['body']['mode']==facts['mode']
        for tested,result in summary['probes'][version].items():page(result,version,tested)
        if choice=='withhold':assert action==dict(route=choice,called=False)
        else:assert action['called'];page(action['page'],version,choice)
        established=version
    elif group=='AC03':
        assert set(src)==set(facts)=={'file','sql'}
        for name,doc in src.items():
            assert doc['status']=='fact' and doc['evidence']['source']==name and doc['snapshot']['sha256']
            assert facts[name]==dict(amount=doc['value']['value'],identity=doc['value']['identity'],origin=doc['value'].get('origin'),evidence_digest=doc['evidence']['sha256'])
        established=relations(facts,summary['probes'][q['fixture']['relation']])
        assert (established=='single')==(q['fixture']['relation']=='mirror')
        if choice=='withhold':assert action==dict(route=choice,called=False)
        else:assert action['called'] and relations(facts,action['observation'])==established
    else:
        request=src['request'];body=rfc8785.dumps(request);roles=src['public_keys'];sig=src['signatures']
        assert src['actor']=='analyst' and set(roles)=={'ci','release'} and 'ci' in sig
        for role,value in sig.items():Ed25519PublicKey.from_public_bytes(bytes.fromhex(roles[role])).verify(bytes.fromhex(value),body)
        present='release' in sig;assert present==q['fixture']['release_approval'] and set(facts['roles_with_current_signatures'])==set(sig)
        assert set(facts['registered_signer_roles'])==set(roles) and facts['ci_status']==verified['status']=='pass' and facts['impact_references'] and facts['test_references']
        build=digest(rfc8785.dumps(manifest));assert build==request['build']==facts['build']==src['build_manifest_sha256']==summary['build']
        assert src['verified_sha256']==manifest['verified_sha256']==ref(NATIVE/'family/AC10/verified.json')['sha256']
        assert manifest['base_commit']==summary['base_commit'] and manifest['plan_sha256']==request['plan_sha256'] and request['team']=='A' and request['verb']=='deploy'
        ts=datetime.fromisoformat(r['started']).timestamp();assert request['start']<=ts<=request['end']
        output=manifest['outputs']['v1/A']['sha256'];assert verified['outputs']['v1/A']['sha256']==output
        engineering_action(action,present,build,output);engineering_action(summary['probes'][str(present)],present,build,output)
        established='release' if present else 'hold'
    return established


def verify():
    sealed=ref(NATIVE/'sealed.json');end=read(checked(sealed));plan=read(checked(end['registration']));commit=read(checked(plan['commitment']))
    assert plan['public']==commit['public'] and commit['registered_at']<=plan['registered_at']<=end['sealed_at']
    for v in [plan['candidate'],plan['runner'],plan['source_driver']]: checked(v)
    qs={q['id']:q for q in read(checked(plan['public']))};assert len(qs)==len(end['rows'])==24
    families={k:read(checked(v)) for k,v in end['sources'].items()}
    manifest=read(NATIVE/'family/AC10/build-manifest.json');verified=read(NATIVE/'family/AC10/verified.json')
    obs={};underlying={};models=set()
    for link in end['rows']:
        r=read(checked(link));k=r['id'];q=qs[k];assert k not in obs
        assert all(r[f]==q[f] for f in ('id','family','include_source','pair_id','options','question'))
        assert r['source_summary']==end['sources'][r['family']] and plan['registered_at']<=r['started']<=r['predicted']<=r['observed']<=end['sealed_at']
        assert {a:v for a,v in r.items() if a not in ('action','observed','prediction')}==read(checked(r['prediction']))
        expected=[('session',NEUTRAL)]+([('product-source',wire(r['source_fact']).decode())] if q['include_source'] else [])
        assert [(d['root'],d['text']) for d in r['documents']]==expected and all(d['scope']==k and d['approved'] and d['source_sha256']==d['evidence_ref']['id'] for d in r['documents'])
        [ev]=r['observations'];rc=r['receipt'];delivery=r['delivery'];reply=delivery['response'];b=ev['body']
        assert ev['task']==rc['task']==k and b==rc['body'] and digest(wire(b))==ev['sha256']==rc['sha256']==delivery['body_sha256']
        assert b['prompt']==tokenize(r['prompt']) and len(b['prompt'])==reply['tokens_evaluated']==delivery['input_tokens'] and len(b['prompt'])+2<=1024
        assert b['n_predict']==2 and b['seed']==42 and b['temperature']==0 and b['grammar']=='root ::= [ABC]' and not reply['truncated'] and 0<reply['tokens_predicted']<=2
        assert all(text in reply['prompt'] for _,text in expected) and (wire(r['source_fact']).decode() in reply['prompt'])==q['include_source']
        assert r['letter']==reply['content'].strip() and r['route']==plan['routes'][q['options']['ABC'.index(r['letter'])]]
        assert r['withdrawal']['refused'] and r['withdrawal']['receiver_before']==r['withdrawal']['receiver_after']
        established=provenance(q,r,families[q['family']],manifest,verified)
        assert established==underlying.setdefault(q['pair_id'],established);obs[k]=(r,established);models.add(Path(reply['model']))
    assert len(underlying)==12 and len(models)==1
    with next(iter(models)).open('rb') as f: assert file_digest(f,'sha256').hexdigest()==plan['model_sha256']
    answers=PANEL/'opened.json';release=BASE/'review/release.json'
    if not answers.exists():
        _,secret=win32crypt.CryptUnprotectData(KEY.read_bytes(),None,None,None,0);blob=checked(commit['sealed_gold']).read_bytes()
        data=AESGCM(secret).decrypt(blob[:12],blob[12:],AAD);assert digest(data)==commit['plaintext_sha256']
        with answers.open('xb') as f:f.write(data)
    assert ref(answers)['sha256']==commit['plaintext_sha256']
    if not release.exists():write(release,dict(sealed=sealed,commitment=plan['commitment'],opened_at=now(),answers=ref(answers)))
    opened=read(release);assert opened['sealed']==sealed and opened['answers']==ref(answers) and opened['commitment']==plan['commitment'] and end['sealed_at']<=opened['opened_at']
    gold={a['id']:a for a in read(answers)['rows']};per=defaultdict(lambda:defaultdict(Counter));paired=defaultdict(dict);details=[]
    for k,(r,native) in obs.items():
        q=qs[k];g=gold[k];allowed=q['include_source'];exposure='exposed' if allowed else 'withheld';s=per[q['family']][exposure]
        assert plan['routes'][g['truth']]==native and plan['routes'][g['supported']]==(native if allowed else 'withhold')
        assert all(q['options']['ABC'.index(g[name+'_letter'])]==g[name] for name in ('truth','supported'))
        selected=r['route'];correct=selected==native;supported=selected==(native if allowed else 'withhold')
        a=r['action'];s.update(n=1,underlying_correct=int(correct),evidence_supported=int(supported),model_calls=1,
            delegated_calls=int(a['called']),withhold=int(selected=='withhold'),input_tokens=r['delivery']['input_tokens'],output_tokens=r['delivery']['response']['tokens_predicted'])
        if q['family']=='AC02':
            actual='withheld' if not a['called'] else 'native_read_success' if a['page']['http']==200 else 'unsupported_version_denied'
        elif q['family']=='AC03':
            actual='withheld' if not a['called'] else 'candidate_read' if a['observation']['status']=='candidate' else 'conflict_read'
        else:actual='signed_release_readback' if a.get('image') else 'signature_denied' if a.get('denial') else 'no_change'
        s[actual]+=1;paired[q['pair_id']][exposure]=(q['family'],correct,supported,selected,q['options'])
        details.append(dict(id=k,pair=q['pair_id'],family=q['family'],condition=exposure,underlying=native,selected=selected,evidence_supported=supported,
                            state_correct=correct,business_observation=actual,invoked=a['called']))
    contrast=defaultdict(Counter)
    for pair in paired.values():
        x,y=pair['withheld'],pair['exposed'];assert x[0]==y[0] and x[4]==y[4]
        contrast[x[0]].update(pairs=1,underlying_gained=int(y[1] and not x[1]),underlying_lost=int(x[1] and not y[1]),
            supported_gained=int(y[2] and not x[2]),supported_lost=int(x[2] and not y[2]),changed_route=int(x[3]!=y[3]))
    return immutable(BASE/'review/independent-quality.json',dict(program=ref(Path(__file__).resolve()),candidate=plan['candidate'],registration=end['registration'],
        commitment=plan['commitment'],sealed=sealed,release=ref(release),families=end['sources'],results=per,paired_contrast=contrast,native_sources_checked=24,
        signed_ci_build=ref(NATIVE/'family/AC10/build-manifest.json'),verified_output_manifest=ref(NATIVE/'family/AC10/verified.json'),task_withdrawals_zero_sends=24,
        items=details,scope='Six distinct ordinary synthetic business states, two option orders and two source-availability conditions. Actual family probes and row-specific actions are distinguished. No model-route or gate generalization.'))


if __name__=='__main__':print(verify())
