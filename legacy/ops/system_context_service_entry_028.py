"""Repeat each 027 public caller case and directly exercise cardinality and source witnesses."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_context_service_entry_027 as prior
from system_source_acceptance import BASE, ROOT, now, read, ref, save


def multiple(home,out):
    sys.path[:0]=[str(home/'src'),str(home/'tests/context')]
    from context_fixture import authority
    from eaief.context import ContextService
    full=prior.text_table(prior.ROWS)
    changed=[list(r) for r in prior.ROWS]
    changed[-1][2:]=[80,16,5]
    plans={'agreed':[full,full],'disagreed':[full,prior.text_table(changed)],
           'partial':[full,'Operations unavailable today.'],'ordinary-duplicate':[full,full],
           'hard-missing':[full]}
    cases=[]
    for task,panels in plans.items():
        docs=[dict(tenant='A',scope=task,kind='value',text=panel,unit='units/hour',root=f'producer-{n}',
                   known=1,valid_from=0,valid_until=99,approved=True) for n,panel in enumerate(panels)]
        if task=='hard-missing':
            docs[0]['kind']='advisory'
        cases.append(dict(case=task,question='Compare the registered departmental rates.',unit='advice',options=prior.OPTIONS,
                          snap=dict(items=docs),req=dict(tenant='A',scope=task,epoch=3,as_of=18,required=['value'])))
    with TemporaryDirectory(prefix='ctx-multi-',ignore_cleanup_errors=True) as tmp:
        pg=prior.TEMP/'eaief-dev-51fad9a6/core-pg/pgsql/bin'
        with authority(home/'.runtime/verified',pg,Path(tmp),cases) as a:
            def unexpected_tokenizer(_):
                raise AssertionError('Direct facts or invalid context should not invoke the model tokenizer')
            port=ContextService(a['catalog'],a['gate'],out/'contexts.sqlite',unexpected_tokenizer,a['resolve_credential'])
            rows=[]
            for c in cases:
                task=c['case']
                if task!='ordinary-duplicate':
                    a['grant'](task,2,dict(rate_comparison=dict(heading=prior.HEADING,periods=prior.PERIODS,delivery='facts')))
                try:
                    handle=port.prepare(task,c['question'],'full')
                    result=port.deliver(handle)
                except ValueError as exc:
                    if task not in ('ordinary-duplicate','hard-missing') or str(exc)!='missing_conflicting_or_unverified':
                        raise
                    result=dict(status='rejected',reason=str(exc))
                    handle=None
                rows.append(dict(case=task,panels=plans[task],reference=handle,result=result,arrivals=len(a['receiver'])))
    assert [r['result']['status'] for r in rows]==['verified','clarification_required','clarification_required','rejected','rejected']
    witnesses=rows[0]['result']['response']['facts']['witnesses']
    assert len({x['source']['id'] for x in witnesses})==len({x['evidence']['id'] for x in witnesses})==2
    assert all(x['source']['tenant']=='site_east' and x['snapshot'] for x in witnesses) and all(r['arrivals']==0 for r in rows)
    save(out/'observations.json',rows)


def run():
    candidate=BASE/'release-028/candidate/EAIEF-REF.zip'
    base=BASE/'remediation-028/service-entrypoint'
    base.mkdir(exist_ok=True,parents=True)
    i=1
    while (base/f'run-{i:03d}').exists():
        i+=1
    out=base/f'run-{i:03d}'
    out.mkdir()
    for group in ('original','multiple'):
        (out/group).mkdir()
    save(out/'protocol.json',dict(candidate=ref(candidate),registered_at=now(),runner=ref(Path(__file__).resolve()),
         original_driver=ref(Path(prior.__file__)),parent=ref(BASE/'release-027/candidate/EAIEF-REF.zip'),
         comparator=ref(BASE/'remediation-027/service-entrypoint/027/run-001/end.json'),data_origin='SYNTHETIC',
         expectation='Repeat all original 027 service receipts and withdrawal. Two independent agreeing authorized tables yield two witnesses, disagreement or an incomplete table produces clarification. Ordinary duplicate required values and absent mandatory values still refuse.'))
    registration=ref(out/'protocol.json')
    sys.path.insert(0,str(ROOT/'tests/reference_revision/f4'))
    import candidate_env
    with TemporaryDirectory(prefix='ctx028-',ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve()
        candidate_env.CANDIDATE=candidate
        candidate_env.stage(home,'trial')
        started=now()
        child=subprocess.run([prior.TEMP/'e3q11a/service/python.exe','-I','-B','-X','utf8',__file__,'child',home,out],
                             cwd=home,capture_output=True,timeout=300)
        (out/'process.log').write_bytes(child.stdout+child.stderr)
        save(out/'end.json',dict(registration=registration,started_at=started,ended_at=now(),code=child.returncode,
             raw=[ref(p) for p in sorted(out.rglob('*')) if p.is_file()]))
        child.check_returncode()
    print(out)


if __name__=='__main__':
    if len(sys.argv)>1:
        home,out=map(Path,sys.argv[2:])
        prior.exercise(home,out/'original','027')
        multiple(home,out/'multiple')
    else:
        run()
