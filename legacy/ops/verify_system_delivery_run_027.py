"""Exercise the ordinary product caller against unopened synthetic delivery requests."""
from hashlib import sha256
import json
from pathlib import Path
import shutil,subprocess,sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_blind_run_025 import now,write
from verify_system_reuse import OUT,checked,read,ref
from system_evaluation_choices import TEMP,SERVICE,MODEL,candidate_env

BASE=OUT.parent/'remediation-027';PANEL=BASE/'blind';RUN=BASE/'review/blind-native'
ARMS=('026','027')


def item(ident,text,i):
    return dict(kind='value',text=text,unit='record',scope=ident,root=f'snapshot/{ident}/{i}',approved=True,tenant='A',known=1,valid_from=1,valid_until=40)


def worker(home,arm):
    def guard(event,args):
        if event=='open' and isinstance(args[0],str):
            path=Path(args[0]).resolve()
            if path.is_relative_to(PANEL) or path.name=='typed-delivery-027.dpapi': raise PermissionError('Public questions only')
    sys.addaudithook(guard)
    sys.path[:0]=[str(home/'src'),str(home/'tests/context')]
    import eaief
    eaief.__path__=[str(home/'src/eaief')]
    from eaief import context
    from context_fixture import authority
    from native_model import LocalModel
    reg=read(RUN/'registration.json')
    member='src/eaief/context/__init__.py'
    with ZipFile(checked(reg['archives'][arm])) as z: assert Path(context.__file__).resolve()==home/member and (home/member).read_bytes()==z.read(member)
    file=home/'public.json';assert sha256(file.read_bytes()).hexdigest()==reg['public']['sha256']
    queries=[q for q in read(file) if arm=='027' or q['purpose']!='direct']
    cases=[dict(case=q['id'],question=q['question'],kind='value',unit='decision',options=list('ABC'),
                req=dict(tenant='A',scope=q['id'],epoch=4,as_of=18,required=['value']),
                snap=dict(items=[item(q['id'],text,i) for i,text in enumerate(q['documents'])])) for q in queries]
    model=LocalModel(home/'.runtime/verified',TEMP/'e3q11-llama',MODEL);assert model.weights_sha256==reg['weights']
    with TemporaryDirectory(prefix='del027-pg-') as scratch:
        work=Path(scratch)
        with authority(home/'.runtime/verified',TEMP/'eaief-dev-51fad9a6/core-pg/pgsql/bin',work,cases) as env,model.server() as infer:
            service=context.ContextService(env['catalog'],env['gate'],work/'contexts.sqlite',model.tokenize,env['resolve_credential'])
            for q in queries:
                k=q['id'];grant=dict(choice_options=q['options'],prompt_suffix='',output_cap=2,token_budget=1024,
                    model_options=dict(seed=42,temperature=0,grammar='root ::= [ABC]',stop=['\n']))
                if q['purpose']!='ordinary_choice':grant['rate_comparison']=dict(heading=q['heading'],periods=q['periods'])
                if q['purpose']=='direct':grant['rate_comparison']['delivery']='facts'
                env['grant'](k,2,grant);events=[]
                def sink(task,strategy,body):
                    ob=dict(task=task,body=json.loads(body),sha256=sha256(body).hexdigest());events.append(ob)
                    ob['response']=infer(body);return ob['response']
                env['handler'][0]=sink
                def observed(handle):
                    before=len(env['receiver']);start=len(events);answer={}
                    try:answer['receipt']=service.deliver(handle)
                    except (ValueError,PermissionError) as exc: answer.update(error_type=type(exc).__name__,error=str(exc))
                    return dict(answer,before=before,after=len(env['receiver']),model=events[start:],receiver=env['receiver'][before:])
                ctx=service.prepare(k,q['question'],'full')
                packet=service.reopen(ctx)
                def source():
                    return {k+'/item-'+str(i):env['catalog'].resolve(k+'/item-'+str(i),'context_item',18,18)
                            for i in range(len(q['documents']))}
                row=dict(arm=arm,id=k,started_at=now(),grant=grant,context=ctx,documents=packet['documents'],source=source(),prompt=packet['prompt'],initial=observed(ctx))
                if 'replacement' in q:
                    changed=item(k,q['replacement'],0);changed['tenant']='site_east'
                    env['item'](k,k+'/item-0',changed,revision=2)
                    row['stale']=observed(ctx)
                    ctx=service.prepare(k,q['question'],'full');packet=service.reopen(ctx)
                    row['revised']=dict(context=ctx,documents=packet['documents'],source=source(),delivery=observed(ctx))
                env['grant'](k,3,dict(allow=False));row['withdrawn']=observed(ctx);row['ended_at']=now()
                write(RUN/'raw'/(arm+'-'+k+'.json'),row)


def execute():
    commit=read(PANEL/'commitment.json'); public=checked(commit['public'])
    prior=read(OUT.parent/'evaluation/decision-matrix-fixed-024/protocol.json')
    archives={a:ref(OUT.parent/f'release-{a}/candidate/EAIEF-REF.zip') for a in ARMS};reg=RUN/'registration.json'
    if not reg.exists():write(reg,dict(registered_at=now(),archives=archives,program=ref(Path(__file__).resolve()),commitment=ref(PANEL/'commitment.json'),
                                     public=ref(public),weights=prior['model_sha256'],runtime=prior['runtime_environment']))
    plan=read(reg);assert plan['archives']==archives and plan['program']==ref(Path(__file__).resolve())
    for arm in ARMS:
        end=RUN/(arm+'.json')
        if end.exists():assert all(checked(r) for r in read(end)['raw']);continue
        assert not list((RUN/'raw').glob(arm+'-*'))
        before=now()
        with TemporaryDirectory(prefix='del027-',ignore_cleanup_errors=True) as temp:
            home=Path(temp).resolve();candidate_env.CANDIDATE=checked(archives[arm]);candidate_env.stage(home,'trial');shutil.copyfile(public,home/'public.json')
            r=subprocess.run([SERVICE,'-I','-B','-X','utf8',str(Path(__file__).resolve()),'worker',home,arm],cwd=home,capture_output=True)
            if r.returncode:
                (RUN/(arm+'-error-'+before.replace(':','-')+'.log')).write_bytes(r.stdout+r.stderr);r.check_returncode()
        raws=[ref(p) for p in sorted((RUN/'raw').glob(arm+'-*.json'))];assert len(raws)==(2 if arm=='026' else 16)
        write(end,dict(arm=arm,archive=archives[arm],started=before,ended=now(),raw=raws))
    sealed=RUN/'sealed.json'
    if not sealed.exists():write(sealed,dict(registration=ref(reg),arms={a:ref(RUN/(a+'.json')) for a in ARMS},sealed_at=now()))
    return ref(sealed)


if __name__=='__main__':
    if sys.argv[1:2]==['worker']:worker(Path(sys.argv[2]).resolve(),sys.argv[3])
    else:print(execute())
