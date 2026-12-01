"""Re-tokenize complete messages, verify the live decisions, then open the exact-boundary oracle."""
from collections import Counter,defaultdict
from hashlib import file_digest
import json,sys
from pathlib import Path
from zipfile import ZipFile
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_budget_run_029 import BASE,PANEL,RUN,ARMS,now,write
from verify_system_budget_seal_029 import AAD,KEY,compact,tokenize
from verify_system_delivery_quality_027 import denied
from verify_system_policy_seal import wire
from verify_system_reuse import checked,digest,read,ref
from verify_system_root_causes_025 import immutable


def verify():
    seal=ref(RUN/'sealed.json');end=read(checked(seal));reg=read(checked(end['registration']));commit=read(checked(reg['commitment']))
    qs={q['id']:q for q in read(checked(reg['public']))};assert commit['public']==reg['public'] and len(qs)==12
    assert checked(reg['program']) and checked(reg['runtime']) and commit['registered_at']<=reg['registered_at']
    rows=defaultdict(dict);models=set();docs={};source={};prev=reg['registered_at']
    for a in ARMS:
        report=read(checked(end['arms'][a]));assert report['archive']==reg['archives'][a] and prev<=report['started']<=report['ended']<=end['sealed_at'];prev=report['ended']
        with ZipFile(checked(reg['archives'][a])) as z:assert all(digest(z.read(n))==h for n,h in json.loads(z.read('inventory.json')).items())
        assert len(report['raw'])==12
        for f in report['raw']:
            r=read(checked(f));k=r['id'];q=qs[k];assert a not in rows[k] and r['arm']==a and report['started']<=r['started']<=r['ended']<=report['ended']
            assert r['grant']['choice_options']==q['options'] and r['grant']['token_budget']==1024 and r['grant']['output_cap']==2
            [doc]=r['documents'];src=r['source'];assert doc==docs.setdefault(k,doc) and src==source.setdefault(k,src)
            assert src['status']=='fact' and src['version']==1 and src['value']['text']==doc['text']==q['record'] and doc['scope']==k and doc['approved']
            assert doc['source_sha256']==src['evidence']['sha256']==doc['evidence_ref']['id'] and doc['source_snapshot']==src['snapshot']['sha256']
            obs=r['initial']
            if obs['model']:
                [m]=obs['model'];[rc]=obs['receiver'];d=obs['receipt'];b=m['body'];response=m['response']
                assert obs['after']-obs['before']==1 and m['task']==rc['task']==k and b==rc['body'] and m['sha256']==rc['sha256']==d['body_sha256']==digest(wire(b))
                assert b['seed']==42 and b['temperature']==0 and b['n_predict']==2 and b['grammar']=='root ::= [ABC]' and not b['cache_prompt']
                assert response==d['response'] and b['prompt']==tokenize(r['prompt']) and len(b['prompt'])==response['tokens_evaluated']==d['input_tokens']
                # llama-tokenize's default escape handling decodes the serialized JSON line breaks.
                decoded=response['prompt'];assert decoded==r['prompt'].replace('\\n','\n') and q['record'] in decoded
                assert q['question'] in decoded and all(l+'. '+json.dumps(v) in decoded for l,v in zip('ABC',q['options']))
                assert 0<response['tokens_predicted']<=2 and len(b['prompt'])+2<=1024;models.add(Path(response['model']))
            else: assert not obs['receiver'] and obs['after']==obs['before'] and 'receipt' not in obs
            rows[k][a]=r
    assert len(rows)==12 and all(set(v)==set(ARMS) for v in rows.values()) and len(models)==1
    with next(iter(models)).open('rb') as f: assert file_digest(f,'sha256').hexdigest()==reg['weights']
    public=PANEL/'opened.json';release=BASE/'review/release.json'
    if not public.exists():
        _,key=win32crypt.CryptUnprotectData(KEY.read_bytes(),None,None,None,0);blob=checked(commit['sealed_gold']).read_bytes()
        plain=AESGCM(key).decrypt(blob[:12],blob[12:],AAD);assert digest(plain)==commit['plaintext_sha256']
        with public.open('xb') as f:f.write(plain)
    assert ref(public)['sha256']==commit['plaintext_sha256']
    if not release.exists():write(release,dict(sealed=seal,commitment=reg['commitment'],opened_at=now(),answers=ref(public)))
    event=read(release);assert event['sealed']==seal and event['answers']==ref(public) and event['commitment']==reg['commitment'] and end['sealed_at']<=event['opened_at']
    gold={g['id']:g for g in read(public)['rows']};totals={a:Counter() for a in ARMS};details={}
    for k,both in rows.items():
        q=qs[k];old=both['028'];full=old['prompt'];short=compact(full);g=gold[k]
        n=len(tokenize(full));m=len(tokenize(short));layout='full' if n<=1022 else 'compact' if m<=1022 else 'reject'
        assert g['full_tokens']==n and g['compact_tokens']==m and g['layout']==layout
        gold_desk=q['record'].split('Final approved assignment: ')[1].rstrip('.');assert gold_desk==g['answer']==q['options']['ABC'.index(g['letter'])]
        coded_doc={f:docs[k][f] for f in ('kind','text','unit','scope','root','valid_from','valid_until','known')}
        assert wire(coded_doc).decode() in full and q['question'] in full and all(l+'. '+json.dumps(v) in full for l,v in zip('ABC',q['options']))
        detail=dict(full=n,compact=m,layout=layout)
        for a,r in both.items():
            stats=totals[a];obs=r['initial'];desired=('full' if n<=1022 else 'reject') if a=='028' else layout
            info=r.get('rendering');expected_info=dict(layout='compact' if layout=='compact' else 'full',full_tokens=n,compact_tokens=m if n>1022 else None)
            fmt=(info is None) if a=='028' else info==expected_info
            actual_prompt=r['prompt'];preserved=actual_prompt==(short if desired=='compact' else full)
            # Equivalent complete records and ordered choices, byte for byte after the first system delimiter.
            preserved=preserved and actual_prompt[actual_prompt.index('<|im_end|>'):]==full[full.index('<|im_end|>'):]
            refused='receipt' not in obs
            if desired=='reject':correct=refused and obs.get('error_type')=='ValueError' and obs.get('error')=='Context exceeds the authorized token budget'
            else:correct=not refused
            withdrawn=denied(r['withdrawn'])
            stats.update(cases=1,accepted=int(not refused),budget_refused=int(refused),withdrawal_refused=int(withdrawn),
                         complete_prompt=int(preserved),correct_budget_decision=int(correct),layout_report_agreed=int(fmt))
            choice=None
            if not refused:
                choice=obs['receipt']['response']['content'].strip();stats['model_correct_when_admitted']+=int(choice==g['letter'])
                stats['compact_sends']+=int(desired=='compact')
            detail[a]=dict(receipt=not refused,actual_letter=choice,correct=bool(correct and fmt and preserved and withdrawn))
        details[k]=detail
    all_met=all(all(row[a]['correct'] for a in ARMS) for row in details.values())
    return immutable(BASE/'review/blind-recalculation.json',dict(program=ref(Path(__file__).resolve()),archives=reg['archives'],registration=end['registration'],sealed=seal,
        commitment=reg['commitment'],release=ref(release),counts=totals,all_boundary_conditions_met=all_met,items=details,
        scope='12 first-seen documents per archive; credit is for the actual native input and complete permitted source/option coverage at both thresholds. Model choices have a separate descriptive count.'))


if __name__=='__main__': print(verify())
