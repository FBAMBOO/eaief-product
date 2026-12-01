"""Independently assess the live query, four empty-specification cases and original AC05 assertions."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,read,ref,checked,classify,save


def verify():
    folder=OUT.parent/'release-024/query-gate/run-001'
    end=ref(folder/'end.json');e=read(checked(end));reg=e['registration'];p=read(checked(reg))
    assert p['candidate']==e['candidate']==read(OUT/'installed-reference-024.json')['candidate']
    assert e['exit']=={'query':0,'empty':0} and p['registered_at']<=e['started_at']<=e['ended_at']
    wire=e['raw'][:]
    for f in wire:checked(f)
    a=read(folder/'empty/raw.json');q=read(folder/'query/raw.json')
    assert a['valid_control']['tool_invocations']==1
    rows=[['2026-10','A',800,100,8],['2026-10','B',400,100,4],['2026-11','A',350,50,7],['2026-11','B',450,150,3]]
    assert a['valid_control']['rows']==rows
    statuses=[]
    for item in a['experiments']:
        assert item['receiver_before']==item['receiver_after']==0 and item['query_subprocesses_before']==item['query_subprocesses_after']==1
        v=item['evaluation']['value'];statuses.append(v['decision']);assert item['attempt']['kind']=='error'
        assert v['gaps'] or v['reason']=='missing_capability'
        if item['submitted']=={}:assert v['gaps'][0]['requirement']=='TaskSpecification'
    assert statuses==['NotEvaluated','Blocked','NotEvaluated','NotEvaluated']
    events=q['events'];assert len(q['native_query_start_events'])==3
    assert [r['report']['decision'] for r in events]==['Ready','Blocked','Ready','Blocked','Ready','Blocked']
    assert len({r['business_data_sha256'][0] for r in events})==1
    for i,r in enumerate(events):
        assert r['source_serial']==i+1 and r['receiver_count']==[0,0] and r['business_data_sha256'][0]==r['business_data_sha256'][1]
        begin,finish=r['query_worker_count']
        if i%2:
            assert r['native'] is None and r['error'] and begin==finish
        else:
            assert r['native']['rows']==rows and r['native']['executed']==1 and finish==begin+1
    gaps=events[1]['report']['gaps']
    assert {g['requirement'].split(':')[-1] for g in gaps}=={'grain','formula','watermark'} and all(g['owner'] and g['reason'] and g['impact'] and g['resolution'] for g in gaps)
    assert events[3]['report']['reason']=='dependency_cycle' and events[-1]['report']['gaps'][0]['requirement'].endswith(':watermark')
    source=OUT.parent/'release-024/scoped-task/run-001/gates'
    extra=ref(source/'end.json');ext=read(checked(extra));assert ext['candidate']==p['candidate']
    if not (p['registered_at']>=ext['ended_at']):raise AssertionError('Original control window')
    c={x['test']:x['actual'] for x in read(source/'raw/checks.json') if x['case'].startswith('T-AC05')}
    assert len(c)==10 and c['unknown alternative']==['Blocked','unresolved_dependency'] and c['no model receiver calls while blocked']==0
    wire += [extra,*ext['raw']]
    graph={n['id']:n for n in read(ROOT/'baseline-revisions/CR-F2-005/dispatch/dag.json')['nodes']};nodes={}
    notes={'P':'The complete stage ran the indexed four-row SQL query. Removing formula, grain and watermark blocked execution with three named gaps and responsible owners. Restoring them allowed a new four-row query.',
           'N':'Four empty or unknown actual requests produced explicit NotEvaluated/Blocked decisions with no additional tool or model operation. Resource cycles and unresolved alternatives were refused.',
           'R':'After a valid query completed, withdrawing the source watermark created the corresponding gap and blocked redispatch. The observation source was unchanged; no subsequent tool or model request occurred.'}
    for suffix,note in notes.items():classify(nodes,graph,'SYS-T-AC05-'+suffix,'PASS',note,ref(folder/('empty' if suffix=='N' else 'query')/'raw.json'))
    for node in ('W12-A05','SIGN-AC05'):classify(nodes,graph,node,'PASS',' '.join(notes.values()),ref(folder/'query/raw.json'))
    first=ext['registration'];start=read(checked(first))
    return save('query-gate-024',dict(revision='CR-F2-005',candidate_sha256=read(ROOT/'baseline-revisions/CR-F2-005/manifest.json')['candidate_sha256'],registration=first,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,run_binding=dict(candidate=p['candidate'],dataset=start['data'],runner=p['runner'],raw=[*wire,reg,first],registered_at=start['registered_at'],started_at=ext['started_at'],ended_at=e['ended_at'],window_sources=[reg,end,extra,first],isolation='Two registered sections on release 024 with local PostgreSQL authorities, observed query worker and loopback models.',data_origin='SYNTHETIC')))


if __name__=='__main__':print(verify())
