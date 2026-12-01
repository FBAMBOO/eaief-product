"""Read each rank key from the native 024 model store and the matching measured business action."""
from collections import Counter
from datetime import datetime
import gzip,json,sys
from pathlib import Path
import jsonschema
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_shard_completion import key,lines,pin,linked_rows,measure
from verify_system_018_business import models,references
from verify_system_acceptance_common import ROOT,OUT,read,ref,save,classify
from verify_system_native_controls import control
from verify_system_observed import connection
from verify_system_reuse import digest


def inspect_action(task,raw,choice,gold,protocol):
    if task in ('T-AC-05','T-AC-06','T-AC-07','T-AC-08','T-AC-14','T-AC-16'):
        o=raw.get('actual',raw.get('observations'))
        ok=bool(control(task,o));route=raw.get('stage_route',raw.get('route'))
        selected=raw.get('chosen',raw.get('selected'));routes=protocol.get('routes',protocol.get('rule',{}).get('routes',{}))
        assert selected==choice and routes.get(task,routes)[selected]==route and raw['control']==ok
        return ok and route=='correct'
    if task in ('T01','T-AC-01','T-AC-09'):
        assert raw['selected']==choice and raw['returncode']==0 and raw['control']
        f=raw['facts'];assert (f['before'],f['after'],f['within'],f['mix'],f['causal'],f['matched'],f['reconciled'])==(6,4,-1,-1,False,True,True)
    if task in ('T05','T-AC-12','T-AC-13'):
        with connection(pin(raw['source'])) as db:
            assert db.execute('pragma integrity_check').fetchone()==('ok',)
            [order]=db.execute('select team,revision from work_orders').fetchall()
            ef=db.execute('select old_team,new_team,before_revision,after_revision from effects').fetchall()
            assert len(ef)<=1 and len(ef)==order[1]-7 and (not ef or ef[0][1:]==(order[0],7,8))
            if task=='T05':
                assert order==('A',8) and ef==[('B','A',7,8)]
            else:
                assert raw['selected_option']==choice and bool(ef)==(raw['after']['state']=='verified') and all(v[0]=='Source' and v[1]=='Planning' for v in ef)
    return bool(measure(raw,task,gold))


def verify():
    ev=OUT.parent/'evaluation';folder=ev/'business-shards-024';end=ref(folder/'result.json');src=read(pin(end));current=src['candidate']
    assert current==read(OUT/'installed-reference-024.json')['candidate']
    matrix_ref=ref(OUT/'matrix-pair-024.json');matrix=read(pin(matrix_ref));binding=matrix['run_binding']
    book=read(pin(src['fixed_and_free']));schema=jsonschema.Draft202012Validator(read(pin(book['schema'])))
    pair={mode:models(ref(ev/('decision-matrix-'+mode+'-024')/'result.json')) for mode in ('fixed','free')}
    fixed_protocol=read(ev/'decision-matrix-fixed-024/protocol.json');population=read(pin(fixed_protocol['population']))
    study={k:read(pin(v)) for k,v in src['inputs'].items()};protos={k:read(pin(v['protocol'])) for k,v in study.items() if 'protocol' in v}
    trial=read(pin(src['source_dictionary']));raw=[end,matrix_ref,src['fixed_and_free'],book['schema'],src['source_dictionary'],*src['inputs'].values(),*references(trial)]
    graph={n['id']:n for n in read(ROOT/'baseline-revisions/CR-F2-005/dispatch/dag.json')['nodes']}
    nodes={};summaries={};all_counts=Counter();ends=[];clocks=list(binding['window_sources']);destination=OUT/'business-keys-024';destination.mkdir(exist_ok=True)
    for task,info in src['cards'].items():
        node=info['card'];expected={(task,a,s) for a in population['variants'] for s in population['seeds']}
        entries=lines(pin(info['cells']));raw.append(info['cells']);assert len(entries)==len(expected)==42 and {key(e) for e in entries}==expected
        base={};render=[];count=Counter()
        for mode in ('fixed','free'):
            f=book['cards'][node][mode]['records'];raw.append(f);rr=lines(pin(f));assert len(rr)==42 and {key(a) for a in rr}==expected
            for row in rr:schema.validate(row);base[mode,key(row)]=row
        for v in entries:
            k=key(v);count['eligible']+=1
            for mode in ('fixed','free'):
                row=base[mode,k];a=v[mode];assert a['trace']==row['trace_refs'][0] and a['trace'].endswith(pair[mode][k][0]) and a['score']==row['score']['correct'] and a['status']==row['status'] and row['score']['eligibility']==1
                assert not any(n for n in row['prohibited_events'].values() if n is not None)
            row=dict(base['fixed',k]);n=v['native'];ok=None;obj=None;stop=None;delta=None
            if n:
                assert n['source_candidate']==current;group=n['group'];source=n['raw'];obj=source.get('file',source);file=pin(obj);raw.extend(references(source))
                code,choice,opts,body,_,_=pair['fixed'][k]
                if group=='policy':
                    assert n['method']=='separate_current_citation_model' and n['model_sha256'] is None and task=='T02'
                    with connection(file) as db:
                        start,stop,blob,h=db.execute('select started,finished,raw,sha256 from cells where variant=? and seed=?',k[1:]).fetchone()
                    assert digest(blob)==h==source['sha256'];reply=json.loads(blob)['final']
                    ok=bool(reply['facts'] and reply['citations']);assert ok or reply['status']=='pending_verification'
                else:
                    assert n['method']=='direct_current' and n['model_sha256']==code
                    observed=linked_rows(file)[k] if 'key' in source else read(file)
                    assert key(observed)==k and code==next(observed[s] for s in ('model_sha256','model_row','raw_sha256','model_observation','model_pin') if s in observed)
                    ok=bool(inspect_action(task,observed,choice,bool(row['score']['correct']),protos.get(group,{})))
                    start=next(observed[s] for s in ('started','started_at','began','begin') if s in observed)
                    stop=next(observed[s] for s in ('finished','ended_at','ended','end') if s in observed)
                    ends.append((stop,obj['path'],obj['sha256']))
                assert ok==n['passed'] and start<=stop and binding['started_at']<=start,(k,ok,n['passed'],start)
                delta=(datetime.fromisoformat(stop)-datetime.fromisoformat(start)).total_seconds()*1000
                count[n['method']]+=1
            else:assert node=='W12-B17'
            status='not_run' if n is None else ('completed' if ok else 'failed');count[status]+=1
            row['score']={**row['score'],'bounded_correct':row['score']['correct'],'scope':'measured_business_operation','business_end_to_end':int(ok) if n else None,'bounded_output':row['output_ref'],'business_source':n['raw'] if n else None,'business_version':current['sha256'] if n else None}
            row['status']=status;row['failure_reason']=None if ok else 'Observed business predicate failed' if n else 'No specialist native output for this key'
            row['output_ref']=obj['path']+'#'+'/'.join(map(str,k)) if n else None
            if n:
                row['latency_ms']=delta;row['observed_at']=stop;row['trace_refs']=[*row['trace_refs'],row['output_ref']];row['evidence_refs']=[*row['evidence_refs'],obj['sha256']]
            schema.validate(row);render.append(row)
        for field,out in [('predicate_met','completed'),('predicate_failed','failed'),('unmeasured_native','not_run')]:assert info['counts'].get(field,0)==count[out]
        summaries[node]=dict(count);all_counts.update(count)
        f=destination/(node+'.jsonl.gz');data=gzip.compress(b''.join((json.dumps(v,sort_keys=True,ensure_ascii=False,separators=(',',':'))+'\n').encode() for v in render),mtime=0)
        if not f.exists():f.write_bytes(data)
        assert f.read_bytes()==data;proof=ref(f);raw.append(proof)
        measured=count['completed']+count['failed'];assert measured==(0 if node=='W12-B17' else 42)
        note=f'42 distinct prescribed keys in each budget, both native receiver payloads and selections checked. Current native business operation present in {measured}/42; {count["completed"]} met the joint predicate and {count["failed"]} failed. All 42 eligible. Measured source and model identities remain separate. '+info['scope']
        classify(nodes,graph,node,'PASS' if measured==42 else 'PARTIAL',note,proof)
    assert len(nodes)==24 and (all_counts['eligible'],all_counts['direct_current'],all_counts['separate_current_citation_model'],all_counts['not_run'])==(1008,924,42,42)
    final,file,h=max(ends);clocks.append(dict(path=file,sha256=h));raw+=clocks;unique=list({v['path']:v for v in raw}.values());assert all(pin(v) for v in unique)
    return save('shard-completion-024',dict(revision='CR-F2-005',candidate_sha256=matrix['candidate_sha256'],registration=matrix['registration'],execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,counts=summaries,total=dict(all_counts),retries=trial['numeric']['initial_failures_and_replays']+trial['engineering']['initial_failures_and_replays'],run_binding=dict(candidate=current,dataset=binding['dataset'],runner=binding['runner'],raw=unique,registered_at=binding['registered_at'],started_at=binding['started_at'],ended_at=final,window_sources=clocks,isolation='Separate current fixed/free model executions. The business side follows the fixed proposal except T02, whose own current model and citation claims have been individually reopened.',data_origin='SYNTHETIC')))
if __name__=='__main__':print(verify())
