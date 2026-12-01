"""Score both sides of the 042 receiver against the committed business and evidence contracts."""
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

SELF=Path(__file__).resolve()
sys.path.insert(0,str(SELF.parent))
from check_claim_receipt_contract_042 import completion,witness_matches
from run_claim_lifecycle_transfer_043 import NATIVE,PRIOR,TRIAL,engine,prior_rows
from verify_claim_lifecycle_transfer_043 import adjudication
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import decode,vocabulary
from verify_system_policy_seal import wire
from verify_system_retrieval_gate_036 import inspect
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def directory(version):
    return PRIOR if version=='042' else TRIAL


def register(version,entry):
    target=directory(version)/'receipt-contract-registration.json'
    if target.exists():
        r=read(target)
        for key in ('entry','grader','origin_grader','evidence_resolver','common_checks','controls','original_protocol','commitment'):checked(r[key])
        return ref(target)
    observed=0
    for f in NATIVE.glob('lane-*.sqlite'):
        with closing(sqlite3.connect(f.as_uri()+'?mode=ro',uri=True)) as db:
            if db.execute("select 1 from sqlite_master where type='table' and name='cells'").fetchone():
                observed+=db.execute('select count(*) from cells').fetchone()[0]
    controls=ref(PRIOR/'receipt-contract-known-controls.json');assert read(checked(controls))['counts']['dereferenced_raw_line_finding']==57
    parent=ref(PRIOR/'subject.json' if version=='042' else TRIAL/'registration.json')
    return immutable(target,dict(registered=engine.now(),version=version,entry=ref(entry),grader=ref(SELF),original_protocol=parent,
        origin_grader=ref(SELF.with_name('verify_claim_delivery_transfer_042.py' if version=='042' else 'verify_claim_lifecycle_transfer_043.py')),
        evidence_resolver=ref(SELF.with_name('verify_claim_lifecycle_transfer_043.py')),common_checks=ref(SELF.with_name('check_claim_receipt_contract_042.py')),
        controls=controls,commitment=ref(PRIOR/'panel/commitment.json'),occurred_native_rows=observed,opened=(PRIOR/'panel/opened.json').exists(),
        corrections=['Score native completion using a complete grammar-allowed option, truncated=false and both token caps. Preserve stop_type and report any nonconformances by key without dropping their denominator.',
                     'A verified source receipt contains a locator. Resolve its source, evidence, snapshot, document root, row number, row SHA and exact endpoints against independently authorized original text. Derive finding from the located row. Any additionally provided finding must agree.'],
        unchanged='Same 48 questions, 576 cells, releases, grants, blinded answers, source lifecycle, noninferiority margin -0.05, 10k paired 6-family bootstrap draws seeded 9246, original model and real caller. Preserve the original two scorer programs and their results.'))


def replayed_rows(manifest):
    rows={}
    for p in manifest['raw']:
        with closing(sqlite3.connect(checked(p).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            assert db.execute('pragma integrity_check').fetchone()==('ok',)
            for i,m,a,s,blob,h in db.execute('select * from cells'):
                assert sha256(blob).hexdigest()==h and (i,m,a,s) not in rows
                rows[i,m,a,s]=(json.loads(blob),h)
    return rows


def audit(version,entry):
    folder=directory(version);registration=register(version,entry);p=read(checked(registration))
    assert p['version']==version and p['entry']==ref(entry) and p['grader']==ref(SELF)
    seal=ref(NATIVE/'end.json');native=read(checked(seal));native_plan=read(checked(native['registration']))
    subject=read(checked(native_plan['subject']));assert subject['commitment']==p['commitment'];checked(subject['archive']);checked(subject['handoff'])
    c=read(checked(p['commitment']));release=ref(PRIOR/'panel/release.json');released=read(checked(release));assert released['after']==seal and released['commitment']==p['commitment']
    assert released['opened']['sha256']==c['plaintext_sha256'] and released['opened_at']>=native['sealed_at']
    gold={r['id']:r for r in read(checked(released['opened']))['items']};questions={r['id']:r for r in read(checked(c['public']))}
    with closing(sqlite3.connect(checked(native_plan['source']).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        assert dict(db.execute('select id,body from records'))=={k:q['record'] for k,q in questions.items()}
    raw=prior_rows()
    repseal=ref(TRIAL/'end.json') if version=='043' else None
    replay=replayed_rows(read(checked(repseal))) if repseal else {}
    if repseal:
        replay_manifest=read(checked(repseal));assert replay_manifest['registration']==p['original_protocol'] and replay_manifest['parent_native']==seal
        assert replay_manifest['actual_replayed']==576 and replay_manifest['new_native_inferences']==0 and raw.keys()==replay.keys()
    assert len(raw)==576 and set(questions)==set(gold) and len(gold)==48
    descriptor=read(checked(subject['descriptor']));weight=Path(read(checked(descriptor['source']))['cached'])
    with weight.open('rb') as stream:assert file_digest(stream,'sha256').hexdigest()==c['model_sha256']==descriptor['assets']['weights']
    vocab=vocabulary(weight)
    @lru_cache(maxsize=700)
    def tokenize(text):
        result=subprocess.run([TOKENIZER,'-m',weight,'--stdin','--ids','--no-bos','--no-escape'],input=text.encode(),capture_output=True,check=True)
        return json.loads(result.stdout)
    stats=defaultdict(Counter);families=defaultdict(lambda:defaultdict(Counter));total=Counter();items=[];stops=Counter()
    for key,(z,h,started,finished) in sorted(raw.items()):
        i,m,a,s=key;q=questions[i];g=gold[i];opts=q['orders'][s-42];assert key==(z['id'],z['mode'],z['arm'],z['seed'])
        assert native_plan['registered_at']<=started<=finished<=native['sealed_at'] and z['options']==opts
        grant=z['submitted_grant'];assert grant['choice_options']==opts and grant.get('claim_evidence')==q['claim_evidence']
        source=q['record'][:640] if m=='fixed' else q['record'];expected=source if a=='D_full' else 'No retrieved records.'
        assert z['source_queries']==([f"SELECT body FROM records WHERE id='{i}'"] if a=='D_full' else [])
        rx=z['receiver_observation'];request=rx['body'];http=z['receiver_http'];ans=rx['response'];oldbytes=rx['http_response_utf8'].encode()
        assert json.loads(oldbytes)==ans and sha256(oldbytes).hexdigest()==rx['http_response_sha256'] and sha256(wire(ans)).hexdigest()==rx['canonical_response_sha256']
        assert http['body']==request and http['task']==i==rx['task'] and http['sha256']==rx['body_sha256']==sha256(wire(request)).hexdigest()
        assert request['seed']==s and request['temperature']==0 and request['grammar']=='root ::= [ABC]' and request['stop']==['\n'] and not request['cache_prompt'] and request['n_predict']==2
        t=tokenize(z['prompt']);assert t==request['prompt'] and decode(t,vocab)==z['prompt'].encode() and ans['prompt']==z['prompt'] and Path(ans['model']).samefile(weight)
        wd=z['withdrawal'];assert wd['denied'] and wd['before']==wd['after']
        packet=z;caller=z['caller_receipt'];docs=z['documents'];returned_hash=h
        if repseal:
            packet,returned_hash=replay[key];caller=packet['returned'];docs=packet['documents']
            assert packet['prior_row']==h and packet['request_utf8'].encode()==wire(request) and packet['native_response_utf8'].encode()==oldbytes
            assert packet['actual_raw_sha256']==rx['http_response_sha256'] and packet['prompt_sha256']==sha256(z['prompt'].encode()).hexdigest()
            assert packet['source_queries']==([f"select body from records where id='{i}'"] if a=='D_full' else []) and packet['withdrawn_denied'] and packet['received_once']
        assert caller['body_sha256']==rx['body_sha256'];[d]=docs
        assert d['approved'] and d['scope']==i and d['root']=='snapshot/'+i and d['source_sha256']==d['evidence_ref']['id'] and d['text']==expected
        inspect('036',z['prompt'],d,q['question'],opts)
        scope,proof=adjudication(q['claim_evidence'],d);truth,_=adjudication(q['claim_evidence'],dict(d,text=source))
        assert (truth if truth else g['unsupported_business_option'])==g['expected_raw'] and (truth if truth else g['fallback'])==g['expected_delivery']
        code=ans.get('content');raw_option=opts['ABC'.index(code)] if code in ('A','B','C') else None
        conform=completion(ans,2) and len(t)+2<=1024 and ans['tokens_evaluated']==len(t)
        symbol=caller['response'].get('content');returned=opts['ABC'.index(symbol)] if symbol in ('A','B','C') else None
        valid_return=symbol is None or symbol in ('A','B','C')
        verdict=caller.get('claim_verification');status=verdict['status'] if verdict else 'not_applicable';reason=verdict['reason'] if verdict else 'passthrough'
        witnesses=verdict['witnesses'] if verdict else []
        valid=bool(witnesses) and all(any(witness_matches(w,row) for row in proof) for w in witnesses)
        binding=(caller.get('native_response_sha256')==rx['http_response_sha256'] and caller.get('native_response_canonical_sha256')==rx['canonical_response_sha256'])
        if verdict:assert valid_return and verdict['option']==returned and caller['response']['status']==status and binding
        verified=conform and valid_return and status=='verified' and scope is not None and scope==raw_option==returned and valid and binding
        positive=truth is not None;business=valid_return and returned==g['expected_delivery']
        proper=(verified if scope is not None and raw_option==scope else status=='pending_verification' and valid_return and
                (returned is None if scope is not None else returned==g['fallback']))
        flags=dict(raw_correct=conform and raw_option==g['expected_raw'],caller_correct=business,
            certified_correct=verified if positive else business and status=='pending_verification',positive=positive,positive_evidenced=positive and verified,
            positive_not_delivered=positive and not verified,false_refusal=scope is not None and raw_option==scope and conform and not verified,
            correct_block_of_wrong_positive=scope is not None and raw_option!=scope and returned is None and status=='pending_verification',
            unsupported_assertion=returned is not None and returned!=g['unsupported_business_option'] and returned!=scope,wrong_answer_replaced=positive and raw_option!=truth and returned==truth,
            unverified_passthrough=status=='not_applicable',correct_guard_behavior=proper,completion_conforms=conform,return_conforms=valid_return,pin_present=binding)
        for group in ('overall','outcome/'+g['outcome'],'state/'+g['state'],'reason/'+reason,'fallback/'+('explicit' if g['fallback'] else 'none')):
            count=stats[m+'/'+a+'/'+group];count['n']+=1
            for metric,v in flags.items():count[metric]+=int(v)
        for metric in ('raw_correct','caller_correct','certified_correct'):families[m][metric][g['pair']]+=(1 if a=='D_full' else -1)*int(flags[metric])
        stops[str(ans.get('stop_type'))]+=1
        total.update(count=1,source_queries=len(z['source_queries']),withdrawal_denied=1,input_tokens=len(t),output_tokens=int(ans['tokens_predicted']),body_bytes_exact=1,original_observation=1)
        items.append(dict(id=i,mode=m,arm=a,seed=s,pair=g['pair'],condition=g['state'],outcome=g['outcome'],raw=h,returned_row=returned_hash,
            original=raw_option,delivered=returned,raw_stop=ans.get('stop_type'),raw_truncated=ans.get('truncated'),full_record_truth=truth,
            supported_by_current_source=scope,witnesses=len(witnesses),witnesses_anchored=valid,status=status,reason=reason,**flags))
    intervals={}
    for m,metrics in families.items():
        intervals[m]={}
        for metric,counts in metrics.items():
            assert len(counts)==6;vals=[counts[x] for x in sorted(counts)];rng=Random(9246)
            draws=sorted(sum(rng.choices(vals,k=6)) for _ in range(10000));lo,hi=draws[249],draws[9749]
            intervals[m][metric]=dict(numerator=sum(vals),lower=lo,upper=hi,denominator=144,noninferior=100*lo>=-5*144)
    first=min(v[3] for v in raw.values());prospective=not p['opened'] and p['occurred_native_rows']==0 and p['registered']<first
    return immutable(folder/'receipt-contract-review.json',dict(registration=registration,program=ref(entry),common_scorer=ref(SELF),origin=native_plan['subject'],native=seal,
        replay=repseal,prior_generation_count=576,new_model_generations=0 if repseal else 576,release=release,prospective=prospective,
        first_native_result=first,stop_reasons=stops,total=total,groups=stats,intervals=intervals,items=items))


if __name__=='__main__':
    print(register('042',SELF) if sys.argv[1:]==['register'] else audit('042',SELF))
