"""Run the precommitted public rate tables on separately staged 025 and 026 archives."""
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_blind_run_025 import now,write
from verify_system_reuse import OUT,read,checked,ref
from system_evaluation_choices import TEMP,SERVICE,MODEL,candidate_env

BASE=OUT.parent/'remediation-026'
PANEL=BASE/'blind'
RUN=BASE/'review/blind-native'
ARMS=('025','026')


def worker(home,arm):
    def guard(evt,args):
        if evt=='open' and isinstance(args[0],str):
            p=Path(args[0]).resolve()
            if p.is_relative_to(PANEL) or p.name=='rate-product-026.dpapi':
                raise PermissionError('Product worker is restricted to public questions')
    sys.addaudithook(guard)
    sys.path[:0]=[str(home/'src'),str(home/'tests/context')]
    import eaief
    eaief.__path__=[str(home/'src/eaief')]
    from eaief import context
    from context_fixture import authority
    from native_model import LocalModel
    plan=read(RUN/'registration.json')
    with ZipFile(checked(plan['archives'][arm])) as archive:
        for member in ['src/eaief/context/__init__.py','src/eaief/context/choices.py']+(['src/eaief/context/rate_comparison.py'] if arm=='026' else []):
            assert (home/member).read_bytes()==archive.read(member)
        assert Path(context.__file__).resolve()==home/'src/eaief/context/__init__.py'
    public=home/'public.json';assert sha256(public.read_bytes()).hexdigest()==plan['public']['sha256']
    cases=[];items=sorted(read(public),key=lambda v:v['id']);Random(97241).shuffle(items)
    for q in items:
        ident=q['id']
        cases.append(dict(case=ident,question=q['question'],kind='value',unit='choice',options=list('ABC'),
            req=dict(tenant='A',scope=ident,epoch=4,as_of=18,required=['value']),snap=dict(items=[dict(kind='value',
                text=q['record'],unit='record',scope=ident,root='snapshot/'+ident,approved=True,tenant='A',known=1,valid_from=1,valid_until=40)])))
    input_dir=home/'.runtime/verified';model=LocalModel(input_dir,TEMP/'e3q11-llama',MODEL)
    assert model.weights_sha256==plan['weights']
    with TemporaryDirectory(prefix='eaief-rate-pg-') as tmp:
        work=Path(tmp)
        with authority(input_dir,TEMP/'eaief-dev-51fad9a6/core-pg/pgsql/bin',work,cases) as env,model.server() as send:
            service=context.ContextService(env['catalog'],env['gate'],work/'state.sqlite',model.tokenize,env['resolve_credential'])
            for q in items:
                ident=q['id'];grant=dict(choice_options=q['options'],prompt_suffix='',output_cap=2,token_budget=1024,
                    model_options=dict(seed=42,temperature=0,grammar='root ::= [ABC]',stop=['\n']))
                if arm=='026': grant['rate_comparison']=dict(heading=q['heading'],periods=q['periods'])
                env['grant'](ident,2,grant);start=now();seen=[];ctx=None
                def receive(task,strategy,body):
                    observation=dict(task=task,body=json.loads(body),sha256=sha256(body).hexdigest())
                    seen.append(observation);observation['response']=send(body);return observation['response']
                env['handler'][0]=receive;row=dict(id=ident,arm=arm,started_at=start,grant=grant,received=seen)
                try:
                    ctx=service.prepare(ident,q['question'],'full');packet=service.reopen(ctx)
                    row.update(facts=packet.get('rate_comparison'),documents=packet['documents'],prompt=packet['prompt'])
                    row['delivery']=service.deliver(ctx);row['receiver']=env['receiver'][-1]
                except (ValueError,PermissionError,KeyError) as exc:
                    row['error']=str(exc)
                env['grant'](ident,3,dict(allow=False));before=len(env['receiver']);refused=False
                if ctx:
                    try: service.deliver(ctx)
                    except (ValueError,PermissionError): refused=True
                row.update(ended_at=now(),withdrawal=dict(before=before,after=len(env['receiver']),refused=refused))
                write(RUN/'raw'/(arm+'-'+ident+'.json'),row)


def execute():
    commit=read(PANEL/'commitment.json');public=checked(commit['public'])
    prior=read(OUT.parent/'evaluation/decision-matrix-fixed-024/protocol.json')
    archives={a:ref(OUT.parent/f'release-{a}/candidate/EAIEF-REF.zip') for a in ARMS}
    reg=RUN/'registration.json'
    if not reg.exists():
        write(reg,dict(registered_at=now(),archives=archives,program=ref(Path(__file__).resolve()),commitment=ref(PANEL/'commitment.json'),
                       public=ref(public),weights=prior['model_sha256'],runtime=prior['runtime_environment'],
                       design='Two fresh temporary installations, 025 then 026, same local model, no timing comparison.'))
    p=read(reg);assert p['program']==ref(Path(__file__).resolve()) and p['archives']==archives
    for arm in ARMS:
        path=RUN/(arm+'.json')
        if path.exists(): assert all(checked(f) for f in read(path)['raw']);continue
        assert not list((RUN/'raw').glob(arm+'-*'))
        started=now()
        with TemporaryDirectory(prefix='rate026-',ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=checked(archives[arm]);candidate_env.stage(home,'trial');shutil.copyfile(public,home/'public.json')
            r=subprocess.run([SERVICE,'-I','-B','-X','utf8',str(Path(__file__).resolve()),'worker',home,arm],cwd=home,capture_output=True)
            if r.returncode:
                (RUN/(arm+'-failure-'+started.replace(':','-')+'.log')).write_bytes(r.stdout+r.stderr);r.check_returncode()
        rows=[ref(f) for f in sorted((RUN/'raw').glob(arm+'-*.json'))];assert len(rows)==36
        write(path,dict(arm=arm,candidate=archives[arm],started_at=started,ended_at=now(),raw=rows))
    end=RUN/'sealed.json'
    if not end.exists():write(end,dict(registration=ref(reg),arms={a:ref(RUN/(a+'.json')) for a in ARMS},sealed_at=now()))
    print(ref(end))


if __name__=='__main__':
    if sys.argv[1:2]==['worker']: worker(Path(sys.argv[2]).resolve(),sys.argv[3])
    else: execute()
