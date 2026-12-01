"""Run the two sealed product archives separately with only the public, scoped decisions."""
from datetime import datetime, timezone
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
from system_evaluation_choices import TEMP, SERVICE, MODEL, candidate_env
from verify_system_reuse import ROOT, OUT, checked, ref, read

BASE = OUT.parent/'remediation-025'
PANEL = BASE/'blind'
RUN = BASE/'review/blind-native'
ARMS = ('024','025')


def now():
    return datetime.now(timezone.utc).isoformat()


def write(path, obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('xb') as f:
        f.write((json.dumps(obj,ensure_ascii=False,indent=2)+'\n').encode())
    return ref(path)


def worker(home, arm):
    def guard(event,args):
        if event=='open' and isinstance(args[0], str):
            path=Path(args[0]).resolve()
            if path.is_relative_to(PANEL) or path.name=='remediation-holdout-025.dpapi':
                raise PermissionError('the product runner has only the public copy')
    sys.addaudithook(guard)
    sys.path[:0]=[str(home/'src'),str(home/'tests/context')]
    import eaief
    eaief.__path__=[str(home/'src/eaief')]
    from eaief import context
    from context_fixture import authority
    from native_model import LocalModel
    registration=read(RUN/'registration.json')
    with ZipFile(checked(registration['candidates'][arm])) as archive:
        member='src/eaief/context/__init__.py'
        assert Path(context.__file__).resolve()==home/member and (home/member).read_bytes()==archive.read(member)
        if arm=='025':
            member='src/eaief/context/choices.py'
            assert (home/member).read_bytes()==archive.read(member)
    public=home/'public.json'
    assert sha256(public.read_bytes()).hexdigest()==registration['public']['sha256']
    questions=sorted(read(public),key=lambda q:q['id']);Random(50317).shuffle(questions)
    cases=[]
    for q in questions:
        k=q['id']
        cases.append(dict(case=k,question=q['question'],kind='value',unit='choice',options=list('ABC'),
            req=dict(tenant='A',scope=k,epoch=4,as_of=18,required=['value']),
            snap=dict(items=[dict(kind='value',text=q['record'],unit='record',scope=k,root='snapshot/'+k,
                                  approved=True,tenant='A',known=1,valid_from=1,valid_until=40)])))
    inputs=home/'.runtime/verified';model=LocalModel(inputs,TEMP/'e3q11-llama',MODEL)
    assert model.weights_sha256==registration['weights']
    with TemporaryDirectory(prefix='eaief-025-blind-state-') as tmp:
        work=Path(tmp)
        with authority(inputs,TEMP/'eaief-dev-51fad9a6/core-pg/pgsql/bin',work,cases) as env, model.server() as server:
            service=context.ContextService(env['catalog'],env['gate'],work/'context.sqlite',model.tokenize,env['resolve_credential'])
            for index,q in enumerate(questions):
                grant=dict(token_budget=1024,output_cap=2,model_options=dict(seed=42,temperature=0,grammar='root ::= [ABC]',stop=['\n']))
                if arm=='024':
                    grant['prompt_suffix']=' '.join(k+') '+v for k,v in zip('ABC',q['options']))+' Respond with one letter.'
                else:
                    grant.update(prompt_suffix='',choice_options=q['options'])
                env['grant'](q['id'],2,grant)
                row=dict(arm=arm,id=q['id'],index=index,started=now(),observations=[],grant=grant)
                def receive(task,strategy,body):
                    observation=dict(task=task,strategy=strategy,body=json.loads(body),sha256=sha256(body).hexdigest())
                    row['observations'].append(observation);observation['response']=server(body)
                    return observation['response']
                env['handler'][0]=receive
                ctx=None
                try:
                    ctx=service.prepare(q['id'],q['question'],'full')
                    packet=service.reopen(ctx);row.update(documents=packet['documents'],prompt=packet['prompt'])
                    row['delivery']=service.deliver(ctx)
                    row['receiver']=env['receiver'][-1]
                except (PermissionError,ValueError,KeyError) as exc:
                    row['error']=str(exc)
                env['grant'](q['id'],3,dict(allow=False))
                before=len(env['receiver']);denied=False
                if ctx is not None:
                    try: service.deliver(ctx)
                    except (PermissionError,ValueError): denied=True
                row.update(withdrawal=dict(before=before,after=len(env['receiver']),denied=denied),ended=now())
                write(RUN/'raw'/(arm+'-'+q['id']+'.json'),row)


def execute():
    commit=read(PANEL/'commitment.json');public=checked(commit['public'])
    proto=read(OUT.parent/'evaluation/decision-matrix-fixed-024/protocol.json')
    candidates={arm:ref(OUT.parent/f'release-{arm}/candidate/EAIEF-REF.zip') for arm in ARMS}
    assert len(set(r['sha256'] for r in candidates.values()))==2
    reg=RUN/'registration.json'
    if not reg.exists():
        write(reg,dict(registered_at=now(),candidates=candidates,weights=proto['model_sha256'],runtime=proto['runtime_environment'],
                       runner=ref(Path(__file__).resolve()),commitment=ref(PANEL/'commitment.json'),public=ref(public),
                       order='024 then 025, distinct process and state per version, same case order shuffled seed 50317; no performance comparison.'))
    plan=read(reg)
    assert plan['runner']==ref(Path(__file__).resolve()) and plan['candidates']==candidates
    for arm in ARMS:
        expected=RUN/f'arm-{arm}.json'
        if expected.exists():
            report=read(expected);assert len(report['raw'])==36 and all(checked(r) for r in report['raw'])
            continue
        started=now()
        assert not list((RUN/'raw').glob(arm+'-*.json')), 'partial native run requires explicit retention and adjudication'
        with TemporaryDirectory(prefix='eaief-025-blind-'+arm+'-',ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=checked(candidates[arm]);candidate_env.stage(home,'trial')
            shutil.copyfile(public,home/'public.json')
            proc=subprocess.run([SERVICE,'-I','-B','-X','utf8',str(Path(__file__).resolve()),'worker',str(home),arm],cwd=home,capture_output=True)
            if proc.returncode:
                (RUN/('failure-'+arm+'-'+str(int(datetime.now().timestamp()))+'.log')).write_bytes(proc.stdout+proc.stderr)
                raise RuntimeError(f'Native worker failed ({arm}), see retained log')
        files=[ref(f) for f in sorted((RUN/'raw').glob(arm+'-*.json'))];assert len(files)==36
        write(expected,dict(arm=arm,candidate=candidates[arm],started=started,ended=now(),raw=files))
    sealed=RUN/'sealed.json'
    if not sealed.exists():
        write(sealed,dict(registration=ref(reg),arms={a:ref(RUN/f'arm-{a}.json') for a in ARMS},sealed_at=now()))
    print(ref(sealed))


if __name__=='__main__':
    if sys.argv[1:2]==['worker']: worker(Path(sys.argv[2]).resolve(),sys.argv[3])
    else: execute()
