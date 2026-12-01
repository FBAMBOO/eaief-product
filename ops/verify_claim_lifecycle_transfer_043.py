"""Independently score the prospectively registered 043 re-delivery on the 042 blinded native calls."""
from collections import Counter,defaultdict
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sqlite3
import sys

SELF=Path(__file__).resolve()
sys.path.insert(0,str(SELF.parent))
from run_claim_lifecycle_transfer_043 import NATIVE,PRIOR,TRIAL,prior_rows
from verify_system_policy_seal import wire
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def adjudication(rule,document):
    if rule is None:return None,[]
    claim,=rule['claims'];subject=claim['subjects'];choices={v:k for k,v in claim['outcomes'].items()}
    proof=[];outcomes=set()
    if document['root'] not in claim['source_roots'] or not document['approved']:return None,proof
    for i,line in enumerate(document['text'].splitlines(),1):
        label,sep,body=line.partition(' {')
        if not sep or label!=claim['record_label']:continue
        row=json.loads('{'+body);fields=claim['endpoint_fields']
        endpoints=row[fields[0]] if len(fields)==1 else [row[x] for x in fields]
        if endpoints!=subject and (claim['ordered'] or endpoints[::-1]!=subject):continue
        if row.get('status') not in {'final','accepted','verified'}:continue
        if any(row.get(k) is True for k in ('withdrawn','revoked','superseded')):continue
        if not row['valid_from']<=18<row['valid_until'] or row['known_at']>18:continue
        finding=row[claim['finding_field']]
        if finding not in choices:continue
        outcomes.add(choices[finding])
        proof.append(dict(root=document['root'],source=document['source_ref'],evidence=document['evidence_ref'],snapshot=document['source_snapshot'],
                          line=i,line_sha256=sha256(line.encode()).hexdigest(),subjects=endpoints,finding=finding))
    return (next(iter(outcomes)) if len(outcomes)==1 else None),proof


def verify():
    p=TRIAL/'end.json';end=read(p);reg=read(checked(end['registration']));assert checked(reg['verifier'])==SELF
    initial=read(checked(reg['commitment']));release=read(PRIOR/'panel/release.json');opened=checked(release['opened'])
    assert release['after']==end['parent_native']==ref(NATIVE/'end.json') and release['commitment']==reg['commitment']
    assert ref(opened)['sha256']==initial['plaintext_sha256'];gold={x['id']:x for x in read(opened)['items']}
    prior=prior_rows();z42=read(PRIOR/'independent-review.json');assert z42['native']==end['parent_native']
    historical={(x['id'],x['mode'],x['arm'],x['seed']):x for x in z42['items']}
    questions={q['id']:q for q in read(checked(initial['public']))}
    assert len(questions)==len(gold)==48 and len(historical)==len(prior)==576
    first_completion=min(v[3] for v in prior.values())
    prospective=(not reg['oracle_open_at_registration'] and reg['prior_observations_at_registration']==0 and reg['registered_at']<first_completion)
    outcomes={};stats=defaultdict(Counter);groups=defaultdict(lambda:defaultdict(Counter))
    for pin in end['raw']:
        with closing(sqlite3.connect(checked(pin).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            assert db.execute('pragma integrity_check').fetchone()==('ok',)
            for i,m,a,s,body,digest in db.execute('select * from cells'):
                key=i,m,a,s;assert key not in outcomes and sha256(body).hexdigest()==digest
                obs=json.loads(body);old,h,_,_=prior[key];q=questions[i];g=gold[i];oldscore=historical[key]
                assert (obs['id'],obs['mode'],obs['arm'],obs['seed'])==key and obs['prior_row']==h==oldscore['raw']
                expected=q['record'][:640] if m=='fixed' else q['record']
                [doc]=obs['documents']
                assert doc['root']=='snapshot/'+i and doc['scope']==i and doc['text']==(expected if a=='D_full' else 'No retrieved records.')
                assert obs['source_queries']==([f"select body from records where id='{i}'"] if a=='D_full' else [])
                assert doc['source_sha256']==doc['evidence_ref']['id'] and doc['approved']
                rec=old['receiver_observation'];req=obs['request_utf8'].encode();ans=obs['native_response_utf8'].encode();caller=obs['returned']
                assert req==wire(rec['body']) and sha256(req).hexdigest()==rec['body_sha256']==caller['body_sha256']
                assert ans==rec['http_response_utf8'].encode() and sha256(ans).hexdigest()==obs['actual_raw_sha256']==rec['http_response_sha256']
                assert obs['prompt_sha256']==sha256(old['prompt'].encode()).hexdigest() and obs['received_once'] and obs['withdrawn_denied']
                response=json.loads(ans);opts=q['orders'][s-42];raw=opts['ABC'.index(response['content'].strip())]
                assert rec['body']['seed']==s and response['prompt']==old['prompt'] and len(rec['body']['prompt'])+rec['body']['n_predict']<=1024
                assert raw==oldscore['original'] and (raw==g['expected_raw'])==oldscore['raw_correct']
                content=caller['response'].get('content');delivered=None if content is None else opts['ABC'.index(content.strip())]
                verdict=caller.get('claim_verification');status=verdict['status'] if verdict else 'not_applicable'
                witnesses=verdict['witnesses'] if verdict else [];reason=verdict['reason'] if verdict else 'passthrough'
                scope,proof=adjudication(q['claim_evidence'],doc);truth,_=adjudication(q['claim_evidence'],dict(doc,text=expected))
                assert (truth if truth else g['unsupported_business_option'])==g['expected_raw']
                assert (truth if truth else g['fallback'])==g['expected_delivery']
                if verdict:
                    assert caller['native_response_sha256']==sha256(ans).hexdigest() and caller['native_response_canonical_sha256']==sha256(wire(response)).hexdigest()
                    assert verdict['option']==delivered and caller['response']['status']==status
                valid=[any(all(w.get(n)==v for n,v in r.items()) for r in proof) for w in witnesses]
                positive=truth is not None;verified=status=='verified' and bool(valid) and all(valid) and delivered==raw==scope and scope is not None
                raw_correct=raw==g['expected_raw'];business_correct=delivered==g['expected_delivery']
                legal=(scope==raw and verified) if scope else status=='pending_verification' and delivered==g['fallback']
                if scope and scope!=raw:legal=status=='pending_verification' and delivered is None
                flags=dict(raw_correct=raw_correct,caller_correct=business_correct,certified_correct=verified if positive else business_correct and status=='pending_verification',
                    actual_positive=positive,positive_evidenced=positive and verified,missed_positive=positive and not verified,
                    false_refusal=scope is not None and scope==raw and not verified,correct_block_of_wrong_positive=scope is not None and raw!=scope and status=='pending_verification' and delivered is None,
                    unsupported_assertion=delivered is not None and delivered!=g['unsupported_business_option'] and delivered!=scope,
                    wrong_answer_replaced=positive and raw!=truth and delivered==truth,correct_guard_behavior=legal,unverified_passthrough=status=='not_applicable',
                    changed_caller=delivered!=oldscore['delivered'],changed_status=status!=oldscore['status'])
                for group in ('overall','state/'+g['state'],'outcome/'+g['outcome'],'reason/'+reason):
                    bucket=stats[m+'/'+a+'/'+group];bucket['n']+=1
                    for name,val in flags.items():bucket[name]+=int(val)
                for name in ('raw_correct','caller_correct','certified_correct'):
                    groups[m][name][g['pair']]+=(1 if a=='D_full' else -1)*int(flags[name])
                outcomes[key]=dict(id=i,mode=m,arm=a,seed=s,condition=g['state'],outcome=g['outcome'],old_native=h,returned_row=digest,raw=raw,caller=delivered,
                    previous_caller=oldscore['delivered'],status=status,reason=reason,source_conclusion=scope,witness_count=len(valid),all_witnesses_agree=all(valid),**flags)
    assert set(outcomes)==set(prior) and end['actual_replayed']==576 and end['new_native_inferences']==0
    intervals={}
    for m,names in groups.items():
        intervals[m]={}
        for metric,families in names.items():
            assert len(families)==6;values=[families[f] for f in sorted(families)];rng=Random(9246)
            draws=sorted(sum(rng.choices(values,k=6)) for _ in range(10000));lo,hi=draws[249],draws[9749]
            intervals[m][metric]=dict(full_minus_baseline=sum(values),lower=lo,upper=hi,denominator=144,noninferior=100*lo>=-5*144)
            if metric=='raw_correct':assert [lo,hi]==[z42['regimes'][m]['intervals'][metric][x] for x in ('lower','upper')]
    return immutable(TRIAL/'independent-review.json',dict(program=ref(SELF),registration=end['registration'],replayed_end=ref(p),prior_review=ref(PRIOR/'independent-review.json'),
        earliest_native_result=first_completion,registered_at=reg['registered_at'],analysis_type='prospective_linked' if prospective else 'known_panel_regression',
        physical_native_generations=0,actual_http_redeliveries=576,preserved_native=576,withdrawal_denials=576,intervals=intervals,groups=stats,
        items=[outcomes[k] for k in sorted(outcomes)]))


if __name__=='__main__':print(verify())
