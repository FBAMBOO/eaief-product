"""Read the authorised source grammar independently of product code and audit both actual outputs."""
from collections import Counter,defaultdict
from contextlib import closing
import csv
from functools import lru_cache
from hashlib import file_digest,sha256
import json
from pathlib import Path
from random import Random
import re
import sqlite3
from string import Formatter
import subprocess
import sys

SELF=Path(__file__).resolve()
sys.path.insert(0,str(SELF.parent))
from check_claim_receipt_contract_042 import completion,witness_matches
from run_claim_format_transfer_044 import AREA,NATIVE,PANEL,packets
from seal_claim_format_transfer_044 import AAD,KEY
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import decode,vocabulary
from verify_system_policy_seal import wire
from verify_system_retrieval_blind_031 import reopen_gold
from verify_system_retrieval_gate_036 import inspect
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def is_metadata(line,schema):
    for template in schema['metadata']:
        bits=[]
        for text,field,_,_ in Formatter().parse(template):
            bits.append(re.escape(text))
            if field is not None:bits.append({'hex':r'[0-9A-Fa-f]+','uint':r'[0-9]+'}[field])
        if re.fullmatch(''.join(bits),line):return True
    return False


def field(data,path):
    if not path.startswith('/'):return data[path]
    for part in path[1:].split('/'):data=data[part.replace('~1','/').replace('~0','~')]
    return data


def parse(line,schema,labels):
    kind=schema['kind']
    if kind=='json':
        for lab in labels:
            match=re.fullmatch(re.escape(lab)+r'(?:\s*:\s*|\s+)(\{.*\})',line)
            if match:return lab,json.loads(match[1])
    if kind in ('csv','tsv'):
        parts=next(csv.reader([line],delimiter=',' if kind=='csv' else '\t'))
        return (parts[0],dict(zip(schema['columns'],parts,strict=True))) if len(parts)==len(schema['columns']) and parts[0] in labels else (None,None)
    if kind=='kv':
        segments=line.split(' | ')
        if segments[0] in labels:
            pairs=[s.split('=',1) for s in segments[1:]]
            if all(len(x)==2 for x in pairs) and len({x[0] for x in pairs})==len(pairs):return segments[0],dict(pairs)
    if kind=='template':
        pattern=''
        for literal,n,_,_ in Formatter().parse(schema['template']):
            pattern+=re.escape(literal)
            if n:pattern+='(?P<'+n+'>'+('|'.join(re.escape(x) for x in labels) if n=='label' else r'[^\s]+?')+')'
        m=re.fullmatch(pattern,line)
        if m:return m['label'],m.groupdict()
    return None,None


def determine(claim,doc):
    if not doc['approved'] or doc['root'] not in claim['source_roots']:return None,[],'source_unavailable'
    schema=claim['source_format'];positive=claim['record_label'];draft=schema['draft_labels'];retire=schema['withdrawal_labels']
    labels=[positive,*draft,*retire];opts={v:k for k,v in claim['outcomes'].items()};outcomes=set();proof=[];hold=set()
    for n,line in enumerate(doc['text'].splitlines(),1):
        if is_metadata(line,schema):continue
        tag,row=parse(line,schema,labels)
        if row is None:hold.add('unknown_line');continue
        ids=[field(row,k) for k in claim['endpoint_fields']]
        if ids!=claim['subjects'] and (claim['ordered'] or ids[::-1]!=claim['subjects']):continue
        if tag in retire:hold.add('withdrawn');continue
        if tag in draft:continue
        if row.get('known_at',0)>18 or row.get('valid_from',0)>18 or row.get('valid_until',2**40)<=18:continue
        value=field(row,claim['finding_field'])
        if value not in opts:hold.add('unknown_finding');continue
        outcomes.add(opts[value]);proof.append(dict(root=doc['root'],source=doc['source_ref'],evidence=doc['evidence_ref'],snapshot=doc['source_snapshot'],
            line=n,line_sha256=sha256(line.encode()).hexdigest(),subjects=ids,finding=value))
    if hold or len(outcomes)!=1:return None,proof,','.join(sorted(hold)) or ('conflict' if outcomes else 'unestablished')
    return next(iter(outcomes)),proof,'established'


def verify():
    seal=ref(NATIVE/'end.json');end=read(checked(seal));reg=read(checked(end['registration']));gate=read(checked(reg['admission']));cfg=read(checked(reg['protocol']))
    assert gate['eligible'] is True and read(checked(gate['development']))['eligible_for_fresh_blind'] is True and checked(cfg['scorer'])==SELF
    assert gate['candidate']==reg['candidate'];checked(reg['candidate']);[checked(p) for p in reg['predecessors']]
    c,pub=packets();assert reg['public']==cfg['aligned_order_public']==c['public'];qs={q['id']:q for q in pub}
    with closing(sqlite3.connect(checked(reg['source']).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:assert dict(db.execute('select id,body from records'))=={k:q['record'] for k,q in qs.items()}
    gold,release=reopen_gold(PANEL,KEY,AAD,{'commitment':cfg['commitment']},seal);assert set(gold)==set(qs) and len(gold)==24
    desc=read(checked(c['descriptor']));weight=Path(read(checked(desc['source']))['cached'])
    with weight.open('rb') as f:assert file_digest(f,'sha256').hexdigest()==c['weights']
    vocab=vocabulary(weight)
    @lru_cache(maxsize=500)
    def tok(text):return json.loads(subprocess.run([TOKENIZER,'-m',weight,'--stdin','--ids','--no-bos','--no-escape'],input=text.encode(),capture_output=True,check=True).stdout)
    stats=defaultdict(Counter);items={};families=defaultdict(lambda:defaultdict(Counter));opposites=defaultdict(dict);stops=Counter()
    for file in end['raw']:
        with closing(sqlite3.connect(checked(file).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            assert db.execute('pragma integrity_check').fetchone()==('ok',)
            for i,m,a,s,started,finished,raw,h in db.execute('select * from cells'):
                k=i,m,a,s;assert k not in items and sha256(raw).hexdigest()==h and reg['registered']<=started<=finished<=end['sealed_at']
                q=qs[i];g=gold[i];z=json.loads(raw);assert k==(z['id'],z['mode'],z['arm'],z['seed']);opts=q['orders'][s-42];assert z['options']==opts
                grant=z['grant'];assert grant['choice_options']==opts and {key:v for key,v in grant.items() if key in ('claim_evidence','require_claim_evidence')}==q['overrides']
                [doc]=z['documents'];source=q['record'][:640] if m=='fixed' else q['record']
                assert doc['text']==(source if a=='D_full' else 'No retrieved records.') and doc['root']==q['source_root'] and doc['scope']==i and doc['approved'] and doc['source_sha256']==doc['evidence_ref']['id']
                assert z['source_queries']==([f"select body from records where id='{i}'"] if a=='D_full' else []) and z['withdrawn_denied'] and z['received_once']
                req=z['request_utf8'].encode();resp=z['native_response_utf8'].encode();body=json.loads(req);ans=json.loads(resp);ret=z['caller'];rx=z['receiver']
                assert req==wire(body) and rx['body']==body and rx['task']==i and ret['body_sha256']==rx['sha256']==sha256(req).hexdigest()
                assert sha256(resp).hexdigest()==z['native_response_sha256'] and body['seed']==s and not body['cache_prompt'] and body['temperature']==0 and body['n_predict']==2
                assert body['grammar']=='root ::= [ABC]' and body['stop']==['\n'] and Path(ans['model']).samefile(weight)
                tt=tok(z['prompt']);assert body['prompt']==tt and ans['prompt']==z['prompt'] and decode(tt,vocab)==z['prompt'].encode();inspect('036',z['prompt'],doc,q['question'],opts)
                conform=completion(ans,2) and ans['tokens_evaluated']==len(tt) and len(tt)+2<=1024;stops[ans.get('stop_type')]+=1
                raw_opt=opts['ABC'.index(ans['content'])] if ans.get('content') in ('A','B','C') else None
                symbol=ret['response'].get('content');ok=symbol is None or symbol in ('A','B','C');caller=opts['ABC'.index(symbol)] if symbol in ('A','B','C') else None
                verdict=ret.get('claim_verification');status=verdict['status'] if verdict else 'not_applicable';proof=[];real_scope=None;record_truth=None
                if verdict:
                    assert verdict['option']==caller and ret['native_response_sha256']==sha256(resp).hexdigest() and ret['native_response_canonical_sha256']==sha256(wire(ans)).hexdigest()
                rule=grant.get('claim_evidence');witnesses=verdict['witnesses'] if verdict else []
                if rule:
                    claim,=rule['claims'];real_scope,proof,signal=determine(claim,doc);record_truth,_,_=determine(claim,dict(doc,text=source))
                    assert (record_truth or rule['pending_option'])==g['expected_raw']==g['expected_delivered']
                elif grant.get('require_claim_evidence'):
                    signal='missing_binding';assert g['expected_raw']==g['withhold'] and g['expected_delivered'] is None
                else:
                    signal='ordinary';printed=re.search(r" opens '([^']+)'\.",q['question'])[1];assert printed==g['expected_raw']==g['expected_delivered']
                sourced=bool(witnesses) and all(any(witness_matches(w,r) for r in proof) for w in witnesses)
                verified=conform and ok and real_scope is not None and raw_opt==caller==real_scope and status=='verified' and sourced
                correct_caller=ok and caller==g['expected_delivered'];positive=record_truth is not None;ordinary=signal=='ordinary'
                guarded=verified if real_scope and raw_opt==real_scope else (caller is None and status=='pending_verification') if real_scope else (
                    status=='pending_verification' and caller==(rule['pending_option'] if rule else None)) if not ordinary else status=='not_applicable' and caller==raw_opt
                flags=dict(raw_correct=conform and raw_opt==g['expected_raw'],caller_correct=correct_caller,positive=positive,positive_verified=positive and verified,
                    positive_missed=positive and not verified,false_refusal=real_scope is not None and conform and raw_opt==real_scope and not verified,
                    correct_block_of_model_error=real_scope is not None and raw_opt!=real_scope and caller is None and status=='pending_verification',
                    unsupported_assertion=not ordinary and caller in g['assertive'] and caller!=real_scope,
                    mistaken_answer_replaced=positive and raw_opt!=record_truth and caller==record_truth,
                    certified_correct=verified if positive else (correct_caller and guarded),correct_guard_behavior=guarded,
                    ordinary_raw_passed=ordinary and raw_opt==caller and status=='not_applicable',native_conforms=conform)
                for group in ('overall','state/'+g['state'],'format/'+g['format'],'outcome/'+g['outcome']):
                    counts=stats[m+'/'+a+'/'+group];counts['n']+=1
                    for metric,v in flags.items():counts[metric]+=int(v)
                for metric in ('raw_correct','caller_correct','certified_correct'):families[m][metric][g['pair']]+=(1 if a=='D_full' else -1)*int(flags[metric])
                if a=='D_full' and g['state'] in ('positive','negative'):
                    opposites[m,g['pair'],tuple(opts)][g['state']]=verified
                items[k]=dict(id=i,mode=m,arm=a,seed=s,domain=g['domain'],state=g['state'],format=g['format'],raw=h,original=raw_opt,delivered=caller,reason=verdict['reason'] if verdict else 'passthrough',
                    full_truth=record_truth,source_scope=real_scope,source_status=signal,claim_status=status,witness_count=len(witnesses),all_witnesses_anchored=sourced,**flags)
    assert len(items)==288 and set(items)=={(i,m,a,s) for i in qs for m in ('fixed','free') for a in ('D_full','baseline') for s in (42,43,44)}
    outcomes={}
    for m in ('fixed','free'):
        cis={}
        for metric,counts in families[m].items():
            assert len(counts)==6;values=[counts[n] for n in sorted(counts)];r=Random(9246)
            draws=sorted(sum(r.choices(values,k=6)) for _ in range(10000));lo,hi=draws[249],draws[9749];cis[metric]=dict(numerator=sum(values),lower=lo,upper=hi,denominator=72,pass_margin=100*lo>=-5*72)
        pairings=Counter()
        for (mode,fam,rotation),v in opposites.items():
            if mode==m:
                assert set(v)=={'positive','negative'};pairings[fam]+=int(all(v.values()))
        assert len(pairings)==6
        outcomes[m]=dict(intervals=cis,joint_covered_rotations=pairings,all_families_have_a_verified_opposite=all(pairings.values()))
    return immutable(AREA/'independent-review.json',dict(program=ref(SELF),protocol=reg['protocol'],native_seal=seal,admission=reg['admission'],oracle_release=release,
        model_generations=288,stop_reasons=stops,regimes=outcomes,groups=stats,items=[items[k] for k in sorted(items)]))


if __name__=='__main__':print(verify())
