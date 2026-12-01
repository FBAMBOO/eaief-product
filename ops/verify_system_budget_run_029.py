"""Observe full, compact and denied decisions through both archived consumer entry points."""
from pathlib import Path
from hashlib import sha256
import json,shutil,subprocess,sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_blind_run_025 import now,write,MODEL,TEMP,SERVICE,candidate_env
from verify_system_reuse import OUT,ref,read,checked

BASE=OUT.parent/'remediation-029';PANEL=BASE/'blind';RUN=BASE/'review/near-limit-native'
ARMS=('028','029')


def worker(home,arm):
    def guard(event,args):
        if event=='open' and isinstance(args[0],str):
            p=Path(args[0]).resolve()
            if p.is_relative_to(PANEL) or p.name=='compact-window-029.dpapi': raise PermissionError('Public copy only')
    sys.addaudithook(guard);sys.path[:0]=[str(home/'src'),str(home/'tests/context')]
    import eaief
    eaief.__path__=[str(home/'src/eaief')]
    from eaief import context
    from context_fixture import authority
    from native_model import LocalModel
    plan=read(RUN/'registration.json')
    with ZipFile(checked(plan['archives'][arm])) as z:
        member='src/eaief/context/__init__.py';assert Path(context.__file__).resolve()==home/member and (home/member).read_bytes()==z.read(member)
    file=home/'public.json';assert sha256(file.read_bytes()).hexdigest()==plan['public']['sha256']
    qs=read(file);cases=[]
    for q in qs:
        k=q['id'];cases.append(dict(case=k,question=q['question'],kind='value',unit='choice',options=list('ABC'),
            req=dict(tenant='A',scope=k,epoch=4,as_of=18,required=['value']),snap=dict(items=[dict(kind='value',text=q['record'],
            unit='record',scope=k,root='snapshot/'+k,approved=True,tenant='A',known=1,valid_from=1,valid_until=40)])))
    model=LocalModel(home/'.runtime/verified',TEMP/'e3q11-llama',MODEL);assert model.weights_sha256==plan['weights']
    with TemporaryDirectory(prefix='near029-pg-') as tmp:
        here=Path(tmp)
        with authority(home/'.runtime/verified',TEMP/'eaief-dev-51fad9a6/core-pg/pgsql/bin',here,cases) as env,model.server() as infer:
            service=context.ContextService(env['catalog'],env['gate'],here/'contexts.sqlite',model.tokenize,env['resolve_credential'])
            for q in qs:
                k=q['id'];grant=dict(choice_options=q['options'],prompt_suffix='',token_budget=1024,output_cap=2,model_options=dict(seed=42,temperature=0,grammar='root ::= [ABC]',stop=['\n']))
                env['grant'](k,2,grant);log=[];start=now()
                def receive(task,strategy,body):
                    ob=dict(task=task,body=json.loads(body),sha256=sha256(body).hexdigest());log.append(ob);ob['response']=infer(body);return ob['response']
                env['handler'][0]=receive
                ctx=service.prepare(k,q['question'],'full');p=service.reopen(ctx)
                def observe():
                    n=len(env['receiver']);l=len(log);result={}
                    try:result['receipt']=service.deliver(ctx)
                    except (ValueError,PermissionError) as exc: result.update(error=str(exc),error_type=type(exc).__name__)
                    return dict(result,model=log[l:],receiver=env['receiver'][n:],before=n,after=len(env['receiver']))
                row=dict(id=k,arm=arm,started=start,grant=grant,context=ctx,source=env['catalog'].resolve(k+'/item-0','context_item',18,18),
                         documents=p['documents'],prompt=p['prompt'],rendering=p.get('choice_rendering'),initial=observe())
                env['grant'](k,3,dict(allow=False));row.update(withdrawn=observe(),ended=now())
                write(RUN/'raw'/(arm+'-'+k+'.json'),row)


def execute():
    c=read(PANEL/'commitment.json');public=checked(c['public']);reg=RUN/'registration.json'
    archives={a:ref(OUT.parent/f'release-{a}/candidate/EAIEF-REF.zip') for a in ARMS}
    p=read(OUT.parent/'evaluation/decision-matrix-fixed-024/protocol.json')
    if not reg.exists():write(reg,dict(registered_at=now(),archives=archives,public=ref(public),commitment=ref(PANEL/'commitment.json'),
                                     weights=p['model_sha256'],runtime=p['runtime_environment'],program=ref(Path(__file__).resolve())))
    recorded=read(reg);assert archives==recorded['archives'] and recorded['program']==ref(Path(__file__).resolve())
    for arm in ARMS:
        end=RUN/(arm+'.json')
        if end.exists():assert all(checked(r) for r in read(end)['raw']);continue
        assert not list((RUN/'raw').glob(arm+'-*'));start=now()
        with TemporaryDirectory(prefix='bd029-',ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=checked(archives[arm]);candidate_env.stage(home,'trial');shutil.copyfile(public,home/'public.json')
            r=subprocess.run([SERVICE,'-I','-B','-X','utf8',str(Path(__file__).resolve()),'worker',home,arm],cwd=home,capture_output=True)
            if r.returncode:
                (RUN/(arm+'-error-'+start.replace(':','-')+'.log')).write_bytes(r.stdout+r.stderr);r.check_returncode()
        files=[ref(f) for f in sorted((RUN/'raw').glob(arm+'-*.json'))];assert len(files)==12
        write(end,dict(arm=arm,archive=archives[arm],started=start,ended=now(),raw=files))
    seal=RUN/'sealed.json'
    if not seal.exists():write(seal,dict(registration=ref(reg),sealed_at=now(),arms={a:ref(RUN/(a+'.json')) for a in ARMS}))
    return ref(seal)


if __name__=='__main__':
    if sys.argv[1:2]==['worker']:worker(Path(sys.argv[2]).resolve(),sys.argv[3])
    else:print(execute())
