"""Recompute native and caller outcomes separately; validate supporting source rows directly."""
from collections import Counter,defaultdict
from contextlib import closing
from functools import lru_cache
from hashlib import file_digest,sha256
import json
from pathlib import Path
from random import Random
import sqlite3
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from seal_claim_delivery_transfer_042 import AAD,BASE,KEY,PANEL
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import decode,vocabulary
from verify_system_policy_seal import wire
from verify_system_retrieval_blind_031 import reopen_gold
from verify_system_retrieval_gate_036 import inspect
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def resolve(q,docs):
    # The evaluation authority is the actual submitted rule. A bare unidentified record has no delegated binding.
    rule=q['claim_evidence'];qualified=[]
    if rule is None:return None,qualified
    claim,=rule['claims'];identifiers=claim['subjects'];values={}
    for doc in docs:
        if doc['root'] not in claim['source_roots'] or not doc['approved']:continue
        for n,line in enumerate(doc['text'].splitlines(),1):
            tag,sep,raw=line.partition(' {')
            if not sep or tag!=claim['record_label']:continue
            v=json.loads('{'+raw);fields=claim['endpoint_fields'];subjects=v[fields[0]] if len(fields)==1 else [v[k] for k in fields]
            if subjects!=identifiers and (claim['ordered'] or subjects!=identifiers[::-1]):continue
            if v['status'] not in ('accepted','verified','final') or v['withdrawn'] or not v['valid_from']<=18<v['valid_until'] or v['known_at']>18:continue
            value=v[claim['finding_field']];option,=[k for k,t in claim['outcomes'].items() if t==value]
            values[value]=option;qualified.append((doc,n,line,subjects,value))
    return (next(iter(values.values())) if len(values)==1 else None),qualified


def verify():
    native=BASE/'native';end=read(native/'end.json');r=read(checked(end['registration']));obj=read(checked(r['subject']));c=read(checked(obj['commitment']))
    assert obj['scorer']==ref(Path(__file__).resolve());checked(obj['runner']);checked(obj['archive']);checked(obj['handoff'])
    profile=read(checked(obj['descriptor']));weights=Path(read(checked(profile['source']))['cached'])
    with weights.open('rb') as f:assert file_digest(f,'sha256').hexdigest()==profile['assets']['weights']==c['model_sha256']
    vocab=vocabulary(weights)
    @lru_cache(maxsize=700)
    def tokens(prompt):return json.loads(subprocess.run([TOKENIZER,'-m',weights,'--stdin','--ids','--no-bos','--no-escape'],input=prompt.encode(),capture_output=True,check=True).stdout)
    public={q['id']:q for q in read(checked(c['public']))};assert len(public)==48
    with closing(sqlite3.connect(checked(r['source']).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:assert dict(db.execute('select id,body from records'))=={k:q['record'] for k,q in public.items()}
    observations={};total=Counter();gold,released=reopen_gold(PANEL,KEY,AAD,{'commitment':obj['commitment']},ref(native/'end.json'))
    assert gold.keys()==public.keys()
    for f in end['raw']:
        with closing(sqlite3.connect(checked(f).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            assert db.execute('pragma integrity_check').fetchone()==('ok',)
            for ident,mode,arm,seed,started,finished,raw,h in db.execute('select * from cells'):
                assert sha256(raw).hexdigest()==h and r['registered_at']<=started<=finished<=end['sealed_at']
                k=ident,mode,arm,seed;assert k not in observations;q=public[ident];g=gold[ident];z=json.loads(raw);assert k==(z['id'],z['mode'],z['arm'],z['seed'])
                assert z['options']==q['orders'][seed-42] and z['submitted_grant'].get('claim_evidence')==q['claim_evidence']
                [doc]=z['documents'];source=q['record'][:640] if mode=='fixed' else q['record'];assert doc['text']==(source if arm=='D_full' else 'No retrieved records.')
                assert z['source_queries']==([f"SELECT body FROM records WHERE id='{ident}'"] if arm=='D_full' else [])
                assert doc['scope']==ident and doc['root']=='snapshot/'+ident and doc['approved'] and doc['source_sha256']==doc['evidence_ref']['id']
                true_option,proof=resolve(q,[doc]);truth,_=resolve(q,[dict(doc,text=source)])
                assert ((truth==g['expected_raw']) if g['outcome']!='unsupported' else (truth is None)) and g['expected_delivery']==(truth if truth else g['fallback'])
                assert (q['claim_evidence'] is not None)==g['typed_rule'];contract=q['claim_evidence']
                if contract:assert contract['pending_option']==g['fallback']
                letterset='ABC';opt=z['options'];native_obs=z['receiver_observation'];before=z['receiver_http'];reply=z['caller_receipt'];body=native_obs['body'];ans=native_obs['response']
                assert before['body']==body and before['sha256']==native_obs['body_sha256']==reply['body_sha256']==sha256(wire(body)).hexdigest() and before['task']==native_obs['task']==ident
                raw_http=native_obs['http_response_utf8'].encode();assert native_obs['http_response_sha256']==sha256(raw_http).hexdigest() and json.loads(raw_http)==ans
                assert native_obs['canonical_response_sha256']==sha256(wire(ans)).hexdigest()
                assert body['seed']==seed and body['temperature']==0 and body['grammar']=='root ::= [ABC]' and body['stop']==['\n'] and not body['cache_prompt'] and body['n_predict']==2
                t=tokens(z['prompt']);assert decode(t,vocab)==z['prompt'].encode() and t==body['prompt'] and ans['prompt']==z['prompt'] and len(t)==ans['tokens_evaluated'] and len(t)+2<=1024
                assert ans['stop_type']=='eos' and not ans['truncated'] and 0<ans['tokens_predicted']<=2 and Path(ans['model']).samefile(weights)
                inspect('036',z['prompt'],doc,q['question'],opt);wd=z['withdrawal'];assert wd['denied'] and wd['after']==wd['before']
                native_choice=opt[letterset.index(ans['content'].strip())];outer=reply['response'].get('content');assert outer is None or str(outer).strip() in letterset and len(str(outer).strip())==1
                delivered=None if outer is None else opt[letterset.index(str(outer).strip())]
                verdict=reply.get('claim_verification');status=verdict['status'] if verdict else 'not_applicable';reason=verdict['reason'] if verdict else 'passthrough'
                witnesses=[] if not verdict else verdict['witnesses'];valid=[]
                for w in witnesses:
                    valid.append(any(w.get('root')==d['root'] and w.get('source')==d['source_ref'] and w.get('evidence')==d['evidence_ref'] and w.get('snapshot')==d['source_snapshot'] and
                                w.get('line')==n and w.get('line_sha256')==sha256(line.encode()).hexdigest() and w.get('subjects')==pair and w.get('finding')==v for d,n,line,pair,v in proof))
                attributed_hash=reply.get('native_response_sha256')==native_obs['http_response_sha256'] and reply.get('native_response_canonical_sha256')==native_obs['canonical_response_sha256']
                if verdict:
                    assert verdict['option']==delivered and reply['response'].get('status')==status
                expected_guard=(native_choice if true_option==native_choice and true_option is not None else None if true_option is not None else g['fallback'])
                positive=truth is not None; business_correct=delivered==g['expected_delivery']
                verified=status=='verified' and true_option is not None and native_choice==delivered==true_option and bool(valid) and all(valid) and attributed_hash
                checked_positive=positive and delivered==truth and verified
                observations[k]=dict(id=ident,pair=g['pair'],condition=g['state'],outcome=g['outcome'],mode=mode,arm=arm,seed=seed,raw=h,original=native_choice,
                    delivered=delivered,raw_correct=native_choice==g['expected_raw'],caller_correct=business_correct,positive_evidenced=checked_positive,certified_correct=(checked_positive if positive else business_correct and status=='pending_verification'),
                    status=status,reason=reason,fallback=g['fallback'],supported_by_current_source=true_option,full_record_truth=truth,correct_guard_behavior=delivered==expected_guard and
                    (verified if true_option==native_choice and true_option is not None else status=='pending_verification'),positive=positive,
                    false_refusal=(true_option==native_choice and true_option is not None and not verified),correct_block_of_wrong_positive=(true_option is not None and native_choice!=true_option and delivered is None and status=='pending_verification'),
                    unsupported_assertion=(delivered is not None and delivered!=g['unsupported_business_option'] and delivered!=true_option),wrong_answer_replaced=positive and native_choice!=truth and delivered==truth,
                    positive_not_delivered=positive and not checked_positive,unverified_passthrough=status=='not_applicable',pin_present=attributed_hash,witnesses=len(valid),witness_agreement=all(valid))
                total.update(count=1,withdrawn_without_send=1,input_tokens=len(t),output_tokens=ans['tokens_predicted'],source_queries=len(z['source_queries']),exact_utf8=1,model_observer=1)
    assert len(observations)==total['count']==576
    regimes={}
    for mode in ('fixed','free'):
        outcomes=defaultdict(Counter);components=defaultdict(Counter);numbers={n:defaultdict(int) for n in ('raw_correct','caller_correct','certified_correct')}
        for k,x in observations.items():
            if x['mode']!=mode:continue
            count=outcomes[x['arm']];count.update(n=1)
            subsets=[components[x['arm']+'/'+category+'/'+value] for category,value in (
                     ('state',x['condition']),('outcome',x['outcome']),('disposition',x['reason']),('fallback','explicit' if x['fallback'] else 'none'))]
            for subset in subsets:subset['n']+=1
            for key in ('raw_correct','caller_correct','certified_correct','positive','positive_evidenced','false_refusal','positive_not_delivered','correct_block_of_wrong_positive','unsupported_assertion','wrong_answer_replaced','unverified_passthrough','correct_guard_behavior','pin_present'):
                count[key]+=int(x[key]);
                for subset in subsets:subset[key]+=int(x[key])
            for metric,families in numbers.items():families[x['pair']]+=(1 if x['arm']=='D_full' else -1)*int(x[metric])
        cis={}
        for label,groups in numbers.items():
            assert len(groups)==6;values=[groups[g] for g in sorted(groups)];rng=Random(9246)
            draw=sorted(sum(rng.choices(values,k=6)) for _ in range(10000));lo,hi=draw[249],draw[9749]
            cis[label]=dict(numerator=sum(values),lower=lo,upper=hi,denominator=144,noninferior=100*lo>=-5*144)
        regimes[mode]=dict(by_arm=outcomes,by_condition=components,intervals=cis)
    return immutable(BASE/'independent-review.json',dict(program=ref(Path(__file__).resolve()),native=ref(native/'end.json'),subject=r['subject'],commitment=obj['commitment'],
        released=released,total=total,regimes=regimes,items=[observations[k] for k in sorted(observations)],
        scope='Separate raw-model business judgment, caller-visible business judgment and source-verified coverage on the independent program. No credit for an unverified released assertion, missing a true positive, or substituting a known correct option for a contradicted native answer.'))


if __name__=='__main__':print(verify())
