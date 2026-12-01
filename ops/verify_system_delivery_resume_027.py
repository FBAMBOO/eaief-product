"""Retain the first prepare rejection; collect remaining distinct 027 consumer observations."""
from pathlib import Path
import json,shutil,subprocess,sys
from tempfile import TemporaryDirectory
from hashlib import sha256

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_delivery_run_027 import RUN,PANEL,checked,read,ref,write,now,item,SERVICE,TEMP,MODEL,candidate_env


def worker(home,first):
    def guard(evt,args):
        if evt=='open' and isinstance(args[0],str):
            path=Path(args[0]).resolve()
            if path.is_relative_to(PANEL) or path.name=='typed-delivery-027.dpapi':raise PermissionError('Public copy only')
    sys.addaudithook(guard)
    sys.path[:0]=[str(home/'src'),str(home/'tests/context')]
    import eaief
    eaief.__path__=[str(home/'src/eaief')]
    from eaief.context import ContextService
    from context_fixture import authority
    from native_model import LocalModel
    reg=read(RUN/'registration.json');public=home/'public.json'
    assert sha256(public.read_bytes()).hexdigest()==reg['public']['sha256']
    qs=[q for q in read(public) if not (RUN/'raw'/('027-'+q['id']+'.json')).exists()];assert qs[0]['id']==first
    cases=[dict(case=q['id'],question=q['question'],kind='value',unit='decision',options=list('ABC'),req=dict(tenant='A',scope=q['id'],epoch=4,as_of=18,required=['value']),
                snap=dict(items=[item(q['id'],text,i) for i,text in enumerate(q['documents'])])) for q in qs]
    model=LocalModel(home/'.runtime/verified',TEMP/'e3q11-llama',MODEL);assert model.weights_sha256==reg['weights']
    with TemporaryDirectory(prefix='recdel-pg-') as temp:
        scratch=Path(temp)
        with authority(home/'.runtime/verified',TEMP/'eaief-dev-51fad9a6/core-pg/pgsql/bin',scratch,cases) as env,model.server() as infer:
            service=ContextService(env['catalog'],env['gate'],scratch/'state.sqlite',model.tokenize,env['resolve_credential'])
            for q in qs:
                k=q['id'];grant=dict(choice_options=q['options'],prompt_suffix='',token_budget=1024,output_cap=2,
                    model_options=dict(seed=42,grammar='root ::= [ABC]',temperature=0,stop=['\n']))
                if q['purpose']!='ordinary_choice':grant['rate_comparison']=dict(heading=q['heading'],periods=q['periods'])
                if q['purpose']=='direct':grant['rate_comparison']['delivery']='facts'
                env['grant'](k,2,grant);seen=[]
                def receive(task,strategy,body):
                    rec=dict(task=task,body=json.loads(body),sha256=sha256(body).hexdigest());seen.append(rec);rec['response']=infer(body);return rec['response']
                env['handler'][0]=receive
                def capture(call):
                    n=len(env['receiver']);i=len(seen);obj={}
                    try:obj['receipt']=call()
                    except (PermissionError,ValueError) as exc:obj.update(error=str(exc),error_type=type(exc).__name__)
                    return dict(obj,before=n,after=len(env['receiver']),model=seen[i:],receiver=env['receiver'][n:])
                def prepare():return service.prepare(k,q['question'],'full')
                def source():return {k+'/item-'+str(i):env['catalog'].resolve(k+'/item-'+str(i),'context_item',18,18) for i in range(len(q['documents']))}
                row=dict(id=k,arm='027',grant=grant,started_at=now(),source=source())
                if k==first:
                    # The failed request has already been attempted. Take its actual first exception from the retained log.
                    fail=read(RUN/'recovery.json')['failure'];assert checked(fail).read_text().splitlines()[-1]=='ValueError: missing_conflicting_or_unverified'
                    n=len(env['receiver']);row.update(context=None,documents=[],prepare_rejected=True,initial=dict(error='missing_conflicting_or_unverified',
                        error_type='ValueError',error_log=fail,before=n,after=n,model=[],receiver=[],receiver_check='Fresh recovery process made no call; first trace ends in prepare before deliver.'))
                else:
                    preparation=capture(prepare);ctx=preparation.get('receipt');row['context']=ctx
                    if ctx is None:row.update(prepare_rejected=True,documents=[],initial=preparation)
                    else:
                        packet=service.reopen(ctx);row.update(documents=packet['documents'],prompt=packet['prompt'],initial=capture(lambda:service.deliver(ctx)))
                if 'replacement' in q:
                    ctx=row['context'];assert ctx
                    changed=item(k,q['replacement'],0);changed['tenant']='site_east';env['item'](k,k+'/item-0',changed,revision=2)
                    row['stale']=capture(lambda:service.deliver(ctx));current=prepare();packet=service.reopen(current)
                    row['revised']=dict(context=current,documents=packet['documents'],source=source(),delivery=capture(lambda:service.deliver(current)))
                else:current=row['context']
                env['grant'](k,3,dict(allow=False));row['withdrawn']=capture((lambda:service.deliver(current)) if current else prepare)
                row['withdrawal_entry']='deliver' if current else 'prepare';row['ended_at']=now()
                write(RUN/'raw'/('027-'+k+'.json'),row)


def run():
    reg=RUN/'registration.json';plan=read(reg);public=checked(plan['public']);old=read(public);rows=RUN/'raw'
    dst=RUN/'recovery.json'
    if not dst.exists():
        [log]=RUN.glob('027-error-*.log')
        assert log.read_text().splitlines()[-1]=='ValueError: missing_conflicting_or_unverified'
        idx=next(i for i,q in enumerate(old) if not (rows/('027-'+q['id']+'.json')).exists())
        finished=[ref(rows/('027-'+q['id']+'.json')) for q in old[:idx]]
        assert len(finished)==len(list(rows.glob('027-*.json'))) and idx==5
        write(dst,dict(registered_at=now(),registration=ref(reg),driver=ref(Path(__file__).resolve()),preserved_027=finished,completed_026=ref(RUN/'026.json'),
                       first_rejection=old[idx]['id'],failure=ref(log),rule='Retain terminal original prepare exception for the next ordered public ID; no second attempt at this key. Open an isolated source reader for independent metadata corroboration. Remaining original IDs run once. Gold stays unopened.'))
    plan2=read(dst);assert plan2['driver']==ref(Path(__file__).resolve()) and all(checked(x) for x in plan2['preserved_027'])
    end=RUN/'027.json'
    if not end.exists():
        with TemporaryDirectory(prefix='recdel027-',ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=checked(plan['archives']['027']);candidate_env.stage(home,'trial');shutil.copyfile(public,home/'public.json')
            r=subprocess.run([SERVICE,'-I','-B','-X','utf8',str(Path(__file__).resolve()),'worker',home,plan2['first_rejection']],cwd=home,capture_output=True)
            if r.returncode:
                (RUN/('recovery-error-'+now().replace(':','-')+'.log')).write_bytes(r.stdout+r.stderr);r.check_returncode()
        proofs=[ref(f) for f in sorted(rows.glob('027-*.json'))];assert len(proofs)==16
        write(end,dict(arm='027',archive=plan['archives']['027'],started=min(read(checked(f))['started_at'] for f in proofs),ended=now(),raw=proofs,recovery=ref(dst)))
    sealed=RUN/'sealed.json'
    if not sealed.exists():write(sealed,dict(registration=ref(reg),arms={a:ref(RUN/(a+'.json')) for a in ('026','027')},sealed_at=now(),recovery=ref(dst)))
    return ref(sealed)


if __name__=='__main__':
    if sys.argv[1:2]==['worker']:worker(Path(sys.argv[2]).resolve(),sys.argv[3])
    else:print(run())
