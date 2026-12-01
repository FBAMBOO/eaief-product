"""Submit the full previous regression and newly sealed multi-source cases to the packaged consumer."""
from hashlib import sha256
import json,shutil,subprocess,sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_delivery_run_027 import now,write,item,SERVICE,TEMP,MODEL,candidate_env
from verify_system_reuse import OUT,ref,read,checked

BASE=OUT.parent/'remediation-028';PANEL=BASE/'blind';RUN=BASE/'review/native'


def worker(home):
    def guard(evt,args):
        if evt=='open' and isinstance(args[0],str):
            path=Path(args[0]).resolve()
            if path.is_relative_to(PANEL) or path.name=='typed-sources-028.dpapi': raise PermissionError('Public source copies only')
    sys.addaudithook(guard);sys.path[:0]=[str(home/'src'),str(home/'tests/context')]
    import eaief
    eaief.__path__=[str(home/'src/eaief')]
    from eaief import context
    from context_fixture import authority
    from native_model import LocalModel
    reg=read(RUN/'registration.json')
    with ZipFile(checked(reg['archive'])) as archive:
        member='src/eaief/context/__init__.py'
        assert Path(context.__file__).resolve()==home/member and (home/member).read_bytes()==archive.read(member)
    batch=[]
    for group in ('fresh','regression'):
        path=home/(group+'.json');assert sha256(path.read_bytes()).hexdigest()==reg[group]['sha256']
        batch.extend((group,q) for q in read(path))
    cases=[dict(case=q['id'],question=q['question'],kind='value',unit='decision',options=list('ABC'),
                req=dict(tenant='A',scope=q['id'],epoch=4,as_of=18,required=q.get('required',['value'])),
                snap=dict(items=[item(q['id'],text,i) for i,text in enumerate(q['documents'])])) for _,q in batch]
    model=LocalModel(home/'.runtime/verified',TEMP/'e3q11-llama',MODEL);assert model.weights_sha256==reg['weights']
    with TemporaryDirectory(prefix='scope28-') as tmp:
        work=Path(tmp)
        with authority(home/'.runtime/verified',TEMP/'eaief-dev-51fad9a6/core-pg/pgsql/bin',work,cases) as env,model.server() as infer:
            service=context.ContextService(env['catalog'],env['gate'],work/'context.sqlite',model.tokenize,env['resolve_credential'])
            for group,q in batch:
                k=q['id'];grant=dict(choice_options=q['options'],prompt_suffix='',output_cap=2,token_budget=1024,
                                     model_options=dict(seed=42,temperature=0,grammar='root ::= [ABC]',stop=['\n']))
                if q['purpose']!='ordinary_choice':grant['rate_comparison']=dict(heading=q['heading'],periods=q['periods'])
                if q['purpose']=='direct':grant['rate_comparison']['delivery']='facts'
                env['grant'](k,2,grant);seen=[];versions=[1]*len(q['documents'])
                def update(obj):
                    i=obj['index'];versions[i]+=1
                    changed=item(k,obj['text'],i);changed['tenant']='site_east'
                    env['item'](k,k+'/item-'+str(i),changed,revision=versions[i])
                def source():return {k+'/item-'+str(i):env['catalog'].resolve(k+'/item-'+str(i),'context_item',18,18) for i in range(len(versions))}
                def receive(task,strategy,body):
                    o=dict(task=task,body=json.loads(body),sha256=sha256(body).hexdigest());seen.append(o);o['response']=infer(body);return o['response']
                env['handler'][0]=receive
                def capture(fn):
                    since=len(env['receiver']);offset=len(seen);out={}
                    try:out['receipt']=fn()
                    except (ValueError,PermissionError) as exc:out.update(error_type=type(exc).__name__,error=str(exc))
                    return dict(out,before=since,after=len(env['receiver']),model=seen[offset:],receiver=env['receiver'][since:])
                def prepare():return service.prepare(k,q['question'],'full')
                def observe():
                    proof=dict(source=source());start=capture(prepare);ctx=start.get('receipt');proof['context']=ctx
                    if ctx is None:proof.update(prepare_rejected=True,documents=[],delivery=start)
                    else:
                        packet=service.reopen(ctx);proof.update(documents=packet['documents'],prompt=packet['prompt'],delivery=capture(lambda:service.deliver(ctx)))
                    return proof
                row=dict(group=group,id=k,grant=grant,started=now())
                if q.get('pre_update'):update(q['pre_update'])
                row['initial']=observe();ctx=row['initial']['context']
                after=q.get('followup') or (dict(index=0,text=q['replacement']) if 'replacement' in q else None)
                if after:
                    update(after)
                    row['stale']=capture(lambda:service.deliver(ctx)) if ctx else dict(no_handle=True)
                    row['revised']=observe();ctx=row['revised']['context']
                env['grant'](k,3,dict(allow=False))
                row['withdrawn']=capture((lambda:service.deliver(ctx)) if ctx else prepare)
                row['ended']=now();write(RUN/'raw'/(k+'.json'),row)


def execute():
    commit=read(PANEL/'commitment.json');reg=RUN/'registration.json'
    candidate=ref(OUT.parent/'release-028/candidate/EAIEF-REF.zip')
    parent=read(OUT.parent/'evaluation/decision-matrix-fixed-024/protocol.json')
    if not reg.exists():write(reg,dict(registered_at=now(),archive=candidate,program=ref(Path(__file__).resolve()),commitment=ref(PANEL/'commitment.json'),
                                     fresh=commit['public'],regression=commit['prior_questions'],weights=parent['model_sha256'],runtime=parent['runtime_environment']))
    plan=read(reg);assert plan['program']==ref(Path(__file__).resolve()) and plan['archive']==candidate
    sealed=RUN/'sealed.json'
    if not sealed.exists():
        assert not list((RUN/'raw').glob('*.json'));start=now()
        with TemporaryDirectory(prefix='src028-',ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=checked(candidate);candidate_env.stage(home,'trial')
            for group in ('fresh','regression'):shutil.copyfile(checked(plan[group]),home/(group+'.json'))
            r=subprocess.run([SERVICE,'-I','-B','-X','utf8',str(Path(__file__).resolve()),'worker',home],cwd=home,capture_output=True)
            if r.returncode:
                (RUN/('error-'+start.replace(':','-')+'.log')).write_bytes(r.stdout+r.stderr);r.check_returncode()
        files=[ref(p) for p in sorted((RUN/'raw').glob('*.json'))];assert len(files)==30
        write(sealed,dict(registration=ref(reg),started_at=start,sealed_at=now(),raw=files))
    return ref(sealed)


if __name__=='__main__':
    if sys.argv[1:2]==['worker']:worker(Path(sys.argv[2]).resolve())
    else:print(execute())
