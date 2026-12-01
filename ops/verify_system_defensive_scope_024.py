"""Read existing current ordinary authorization and official historic test evidence, by recorded scope."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,read,ref,checked,classify,save


def verify():
    files=[ref(OUT/s) for s in ('platform-024-CHECK-P02.json','inspector-024.json','knowledge-cases-016-r2.json')]
    source,ui,history=[read(checked(f)) for f in files];same=source['run_binding']['candidate']
    assert ui['run_binding']['candidate']==same==read(OUT/'installed-reference-024.json')['candidate'] and history['run_binding']['candidate']!=same
    before=history['nodes'];assert [before['SYS-T-AC11-'+s]['status'] for s in ('P','N','R')]==['PARTIAL','PARTIAL','PASS']
    d=checked(source['execution']).parent;source_authority=ref(d/'source-authority.json');s=read(checked(source_authority))
    first=ref(d/'observation-02.json');west=ref(d/'observation-04.json');withdrawn=ref(d/'observation-13.json')
    assert read(checked(first))['response']=={'shared':'east-007'} and read(checked(west))['response']=={'shared':'west-007'}
    assert read(checked(withdrawn))['response']['status']=='authorization_denied' and s['source_requests_after_ordinary_denial']==s['source_requests_at_revocation']==len(s['requests']) and s['grants_withdrawn']==1
    d=checked(ui['execution']).parent/'channels';meta=ref(d/'api-cli-parity.json');screen=ref(d/'browser-parity.json')
    a=read(checked(meta));b=read(checked(screen))
    counts=[]
    for role in ('context-requester','context-auditor'):
        assert a[role]['pages']==b[role]['pages'] and a[role]['stale_status']==409 and a[role]['source_withdrawn_csv_status']==403
        counts.append(sum(map(len,a[role]['pages'])))
    assert counts==[31,1] and a['task-analyst']['status']==a['task-analyst']['csv_status']==403
    assert b['task-analyst']['state']=='denied' and b['task-analyst']['items']==[] and b['task-analyst']['visible_operations']==[]
    facts={'SYS-T-AC11-P':'Authorized ordinary same-tenant source reads and the three normal user interfaces were observed. The full original P scenario has no complete current transcript.',
           'SYS-T-AC11-N':'The ordinary protected source rejected a fresh read after withdrawal and the independent source request count stayed 5. The current artifacts do not cover the full registered specialist N case.',
           'SYS-T-AC11-R':'Same-version role and source withdrawal behavior was physically observed: API and CLI returned 403, and the browser denied the restricted role with no visible results. The full former 016-r2 cursor and SSE scope remains bound to its original build.',
           'W12-A11':'Two current reference studies contribute ordinary authorization and post-withdrawal evidence; the product-wide original P/N/R assertions remain incomplete on 024.',
           'SIGN-AC11':'All three complete current case transcripts are prerequisites for adoption. Only ordinary site/role isolation and source withdrawal have current measured support.'}
    nodes={};g={n['id']:n for n in read(ROOT/'baseline-revisions/CR-F2-005/dispatch/dag.json')['nodes']}
    equiv=ref(OUT/'equivalence-024.json');preserved=read(checked(equiv))['nodes']['SYS-T-AC11-R']
    assert preserved.get('status','PASS')=='PASS' and preserved['review']==files[2]
    for node,fact in facts.items():
        if node!='SYS-T-AC11-R':classify(nodes,g,node,'PARTIAL',fact,withdrawn if node.endswith(('-N','-P')) else meta)
    studies=sorted([source,ui],key=lambda d:d['run_binding']['started_at']);earliest=studies[0];latest=max(studies,key=lambda d:d['run_binding']['ended_at'])
    clocks=[v for d in studies for v in d['run_binding']['window_sources']]
    return save('defensive-controls-024',dict(revision='CR-F2-005',candidate_sha256=source['candidate_sha256'],registration=earliest['registration'],execution=latest['execution'],recalculator=ref(Path(__file__).resolve()),nodes=nodes,previous_r_scope=dict(equivalence=equiv,review=files[2],status='PASS'),previous_subject=history['run_binding']['candidate'],previous_case_status={k:v['status'] for k,v in before.items() if 'AC11' in k},run_binding=dict(candidate=same,dataset=source['run_binding']['dataset'],runner=earliest['run_binding']['runner'],raw=files+[equiv,first,west,withdrawn,source_authority,meta,screen,*clocks],registered_at=min(d['run_binding']['registered_at'] for d in studies),started_at=earliest['run_binding']['started_at'],ended_at=latest['run_binding']['ended_at'],window_sources=clocks,isolation='Readback of two previously registered isolated synthetic studies using ordinary authorized roles. Historic special-purpose material remains bound to its actual subject and window.',data_origin='SYNTHETIC')))
if __name__=='__main__':print(verify())
