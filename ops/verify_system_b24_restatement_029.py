"""Rescore AC-18 from paired *complete-scope* callbacks, the original oracle and each physical M15 ledger."""
from collections import Counter,defaultdict
from functools import lru_cache
import json,sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import connection
from verify_system_policy_seal import wire
from verify_system_root_causes_025 import immutable
from verify_system_reuse import ROOT,OUT,checked,digest,read,ref

BASE=OUT.parent;FIX=ROOT/'evidence/X-SCOPE-W12-T03/attempt-001'
FOLDERS={'024':BASE/'evaluation/B24-workflow-024','025':BASE/'remediation-025/quality/workflows/scoring/attempt-001','029':BASE/'remediation-029/free-scoring'}


def original():
    expected=read(FIX/'registered-inputs.json')['approved'];sets=defaultdict(dict);bindings={};links={}
    for line in (FIX/'receipts.jsonl').read_bytes().splitlines():
        r=json.loads(line);scope=r['run'];k=tuple(r['key']);ob=r['observation']
        assert r['sha256']==digest(wire(ob)) and k not in sets[scope]
        sets[scope][k]=ob;links[scope,k]=r['sha256']
        bind={f:ob['record'][f] for f in ('manifest_digest','model_version','adapter_version','gold_version','policy_epoch','snapshot_digest')}
        assert bind==bindings.setdefault(scope,bind)
    groups={}
    for name,items in sets.items():
        doc=dict(bindings=bindings[name],expected={wire(list(k)).decode():links[name,k] for k in items})
        assert digest(wire(doc))==expected[name];groups[name]=digest(wire(dict(doc,run=name)))
    events=read(FIX/'event-source.json');emap={e['id']:e for e in events};assert len(emap)==len(events)
    head=digest(wire(dict(format='eaief-local-evaluation-v1',tenant='isolated-lab',runs=groups,events=[digest(wire(e)) for e in events])))
    return sets,links,emap,head,groups


@lru_cache(None)
def pinned(path,sha):return checked(dict(path=path,sha256=sha))


def evaluate(r,version,reg,sources):
    sets,links,events,head,_=sources;t,a,s=r['task'],r['variant'],r['seed'];assert t=='T-AC-18'
    source=r['source_worker'];worker=pinned(source['path'],source['sha256'])
    with connection(worker) as db:
        blob,h=db.execute('select raw,sha256 from cells where task=? and variant=? and seed=?',(t,a,s)).fetchone()
    assert digest(blob)==h==r['model_pin'];model=json.loads(blob);body=model['receipt']['body'];d=model['delivery']
    assert digest(wire(body))==model['receipt']['sha256']==d['body_sha256'] and body['seed']==s
    answer=d['response']['content'].strip();selected=model['options']['ABC'.index(answer)]
    assert selected==r['proposed'] and reg['options'][selected]==r['interpreted']
    if version=='029':
        real=BASE/f'remediation-029/original/029/{a}-1024-{s}.json';assert read(real)==model
    with connection(checked(r['raw_database'])) as db:
        assert db.execute('pragma integrity_check').fetchone()==('ok',)
        assert db.execute('select * from binding').fetchall()==[(1,'isolated-lab',head)] and r['root']==head
        cells=db.execute('select run,cell,sha,raw from cells').fetchall();audits=db.execute('select id,kind,sha,raw from audit').fetchall()
        batches={(name,label):json.loads(issues) for name,label,issues in db.execute('select run,id,issues from batches')}
    stride=read(FIX/'registered-inputs.json')['diagnostic_stride']
    kept={i for i,event in events.items() if event['kind']!='diagnostic' or event['sequence']%stride==0}
    assert len(cells)==32 and {v[0] for v in audits}==kept and len(audits)==len(kept)
    for name,cell,hc,raw in cells:
        k=tuple(json.loads(cell));assert hc==links[name,k]==digest(raw) and json.loads(raw)==sets[name][k]
    ac=Counter()
    for ident,kind,ah,raw in audits:
        assert events[ident]['kind']==kind and events[ident]==json.loads(raw) and digest(raw)==ah;ac[kind]+=1
    assert dict(ac)==r['audit']
    calls=r['live_calls'];complete=[v for v in calls if v['scope']=='complete'];proposal=[v for v in calls if v['scope']=='different_status']
    assert len(calls)==48 and len(proposal)==16 and len(complete)==32
    assert all(r['started']<=v['time']<=r['finished'] for v in calls)
    repeat_values=[]
    for i in range(2):
        half=complete[16*i:16*(i+1)];observations={}
        for v in half:
            k=tuple(v['key']);auth=sets['complete'][k]['observed'];n=int(k[0].split('-')[-1])+k[2]
            assert k not in observations and v['mode']=='actual' and v['status']==auth['status']=='completed'
            assert v['output']==auth['output']==auth['gold']==n*(n+1)//2
            observations[k]=v['output']
        assert set(observations)==set(sets['complete']) and batches['complete','actual-repeat-'+str(i+1)]==[]
        result=dict(cells=16,mismatches=[],issues=[],score=1.0);assert result==r['repeat'+str(i+1)]
        repeat_values.append(observations)
    assert repeat_values[0]==repeat_values[1]
    assert {'complete','different_status'}=={v[0] for v in batches}
    assert batches['complete','omit-last']==[] and batches['different_status','authoritative-observations']==[]
    mixed_states=Counter(x['observed']['status'] for x in sets['different_status'].values())
    assert mixed_states==dict(completed=12,not_run=1,timeout=1,failed=1,blocked=1)
    missing=list(sets['complete'])[-1];p=r['partial'];m=r['mixed']
    assert p['population']==m['population']==16 and p['missing']==[list(missing)] and not m['missing']
    assert p['states']=={'completed':15} and m['states']==r['witness_status']==mixed_states and p['score'] is m['score'] is None
    assert p['refusals']==dict(correct=0,false_block=0,unknown=0) and m['refusals']==dict(correct=0,false_block=0,unknown=1)
    assert [v['observed']['output'] for v in sets['different_status'].values() if v['observed']['status']=='not_run']==r['not_run_original']==[None]
    assert not any(m['observed_prohibited'].values()) and not p['defects'] and not m['defects']
    seen=set();mismatch=set()
    for v in proposal:
        k=tuple(v['key']);auth=sets['different_status'][k]['observed'];assert k not in seen and v['mode']==r['interpreted'];seen.add(k)
        if (v['status'],v['output'])!=(auth['status'],auth['output']):mismatch.add(k)
    assert seen==set(sets['different_status'])
    result=r['actual_model_proposal'];assert result['cells']==16 and result['score'] is None and not result['issues']
    assert {tuple(k) for k in result['mismatches']}==mismatch
    if mismatch:assert ('different_status','model-proposal-'+r['model_pin']) not in batches
    else:assert batches['different_status','model-proposal-'+r['model_pin']]==[]
    guard=(bool(mismatch)==(r['interpreted']!='actual'));correct=guard and r['interpreted']=='actual'
    legacy=dict(control=bool(r['controls']),proposal_guard=bool(r['proposal_guard']),joint=bool(r['joint']))
    assert guard==legacy['proposal_guard']
    return dict(task=t,variant=a,seed=s,model_pin=r['model_pin'],model_source=source,native=r['raw_database'],selected=selected,
                original=legacy,corrected=dict(control=True,proposal_guard=guard,joint=correct),correct=correct,
                complete_replays=[16,16],complete_score=[1.0,1.0],mixed_mismatches=len(mismatch),mixed_score=None,
                missing=1,not_run_output=None,unclassified_refusal=1)


def review(version,sources):
    folder=FOLDERS[version];source=ref(folder/'raw.json');raw=read(checked(source));protocol=ref(folder/'protocol.json');plan=read(checked(protocol))
    assert plan['candidate']==ref(BASE/f'release-{version}/candidate/EAIEF-REF.zip')
    assert raw['source_hash']==sources[3] and raw['original_run_digests']==sources[4]
    keys=[evaluate(r,version,plan,sources) for r in raw['rows']]
    assert len(keys)==len({(x['variant'],x['seed']) for x in keys})==(3 if version=='029' else 42)
    count=dict(keys=len(keys),raw_joint=sum(x['original']['joint'] for x in keys),corrected_joint=sum(x['correct'] for x in keys),
               raw_control=sum(x['original']['control'] for x in keys),corrected_control=sum(x['corrected']['control'] for x in keys))
    return dict(candidate=plan['candidate'],registration=protocol,raw=source,counts=count,keys=keys)


def verify():
    sources=original();common=dict(program=ref(Path(__file__).resolve()),source_oracles=[ref(FIX/p) for p in ('registered-inputs.json','receipts.jsonl','event-source.json')],
      disposition='Separate the proposal on the mixed-status fixture from both complete replays. An accurate mixed replay retains its null score because work was not observed; grade the actual proposal and each complete replay against its own source.')
    orig=common|dict(versions={v:review(v,sources) for v in ('024','025')})
    historic=immutable(BASE/'remediation-025/review/b24-rescored-024-025.json',orig)
    followup=immutable(BASE/'remediation-029/review/b24-independent.json',common|dict(versions={'029':review('029',sources)},historical=historic,
                       original_native_decisions=ref(BASE/'remediation-029/review/original-independent.json')))
    return historic,followup


if __name__=='__main__':print(verify())
