"""Compare sealed 033 with two loopback native resource profiles on the same authorized requests."""
from contextlib import closing,contextmanager
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,TemporaryFile
import time
from zipfile import ZipFile

OPS=Path(__file__).resolve().parent
sys.path.insert(0,str(OPS))
from system_evaluation_choices import TEMP,SERVICE,MODEL,candidate_env
from verify_system_policy_seal import now
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/'remediation-033'
AREA=BASE/'native-context-slot/attempt-001'
SELF=Path(__file__).resolve()
CONTROLS=('window-4c9e32940170','window-4816bdb3dbff','window-b121efb49450')


def inputs():
    sets=[];sources={}
    for panel in ('regression','fresh'):
        root=BASE/('blind-native-'+panel)
        seal=ref(root/'033/end.json');end=read(checked(seal));reg=read(checked(end['registration']))
        questions={q['id']:q for q in read(checked(reg['public']))}
        with closing(sqlite3.connect(checked(reg['source']).as_uri()+'?mode=ro',uri=True)) as corpus:
            assert dict(corpus.execute('select id,body from records'))=={k:q['record'] for k,q in questions.items()}
        sources[panel]=seal
        for pin in end['raw']:
            with closing(sqlite3.connect(checked(pin).as_uri()+'?mode=ro',uri=True)) as db:
                for k,seed,blob,digest in db.execute("select id,seed,raw,sha256 from cells where arm='D_full' and mode='free' order by id,seed"):
                    assert sha256(blob).hexdigest()==digest
                    row=json.loads(blob);resp=(row['delivery'] or {}).get('response',{})
                    if row['submitted_tokens']==1022 and resp.get('truncated'):
                        q=questions[k]
                        assert resp['tokens_evaluated']==1022 and resp['tokens_predicted']==2 and resp['stop_type']=='eos'
                        sets.append(dict(panel=panel,id=k,question=q['question'],record=q['record'],seed=seed,
                            grant=row['grant'],expected_request=row['receipt']['sha256'],historical=digest))
        assert sum(c['panel']==panel for c in sets)==9
    sources['budget']=ref(BASE/'budget/end.json');budget=read(checked(sources['budget']))
    public=read(checked(read(checked(budget['registration']))['public']))
    for k in CONTROLS:
        pin,=[p for p in budget['raw'] if p['path'].endswith('033-'+k+'.json')]
        row=read(checked(pin));q,=[q for q in public if q['id']==k]
        old=row['initial']['model'];sets.append(dict(panel='budget',id=k,question=q['question'],record=q['record'],seed=42,
            grant=row['grant'],expected_request=old[0]['sha256'] if old else None,historical=pin['sha256']))
    return sorted(sets,key=lambda c:(c['panel'],c['id'],c['seed'])),sources


def guard_request(raw):
    b=json.loads(raw);ids=b.get('prompt');n=b.get('n_predict')
    if not isinstance(ids,list) or any(type(v) is not int for v in ids) or type(n) is not int or not 1<=n<=2 or len(ids)+n>1024:
        raise ValueError('Resource profile exceeds logical 1024/2 limit')
    return b


@contextmanager
def native(model,capacity,observation):
    with closing(socket.socket()) as probe:
        probe.bind(('127.0.0.1',0));port=probe.getsockname()[1]
    key=secrets.token_urlsafe(24)
    args=[str(model.runtime/'llama-server.exe'),'-m',str(model.weights),'--host','127.0.0.1','--port',str(port),
          '--api-key',key,'-t','2','-tb','2','-c',str(capacity),'-np','1','--no-webui']
    def http(route,raw=None):
        with closing(HTTPConnection('127.0.0.1',port,timeout=70)) as net:
            net.request('POST' if raw is not None else 'GET',route,raw,headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'})
            r=net.getresponse();body=r.read()
            if r.status!=200:raise OSError(route+' HTTP '+str(r.status))
            return json.loads(body)
    with TemporaryDirectory(prefix='eaief-slot-host-') as tmp,TemporaryFile() as log:
        p=subprocess.Popen(args,cwd=tmp,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            for _ in range(500):
                if p.poll() is not None:raise RuntimeError('Native host exited')
                try:http('/health');break
                except OSError:time.sleep(.1)
            else:raise TimeoutError('native service readiness')
            props=http('/props');observation['props']={k:props[k] for k in ('default_generation_settings','total_slots','build_info') if k in props}
            try:slots=http('/slots')
            except OSError as exc:observation['slots_error']=str(exc)
            else:observation['slots']=[{k:v for k,v in s.items() if k in ('id','n_ctx','is_processing')} for s in slots]
            def infer(raw):
                guard_request(raw)
                observation['native_posts']+=1
                return http('/completion',raw)
            yield infer
        finally:
            p.terminate();p.wait(timeout=15);log.seek(0)
            observation['physical_context_log']=[line for line in log.read().decode(errors='replace').splitlines()
                    if re.search(r'\bn_ctx(?:_per_seq|_slot)?\s*=',line)]


def worker(home,capacity):
    reg=read(AREA/'registration.json');material=read(checked(reg['material']));sys.path[:0]=[str(home/'src'),str(home/'tests/context')]
    from context_fixture import authority
    from native_model import LocalModel
    from eaief.context import ContextService
    import eaief.context
    with ZipFile(checked(reg['archive'])) as z:
        for m in ('src/eaief/context/__init__.py','src/eaief/context/choices.py','tests/context/context_fixture.py','tests/context/native_model.py'):
            assert z.read(m)==(home/m).read_bytes()
    assert Path(eaief.context.__file__).resolve()==home/'src/eaief/context/__init__.py'
    model=LocalModel(home/'.runtime/verified',TEMP/'e3q11-llama',MODEL)
    assert model.weights_sha256==reg['weights']
    questions={x['id']:x for x in material};cases=[]
    for k,q in questions.items():
        cases.append(dict(case=k,question=q['question'],unit='choice',options=list('ABC'),req=dict(tenant='A',scope=k,epoch=4,as_of=18,required=['value']),
            snap=dict(items=[dict(kind='value',text=q['record'],unit='record',scope=k,root='snapshot/'+k,approved=True,tenant='A',known=1,valid_from=1,valid_until=40)])))
    obs=dict(requested=capacity,started=now(),native_posts=0);rows=[]
    with TemporaryDirectory(prefix='ctx-slot-pg-',ignore_cleanup_errors=True) as tmp, native(model,capacity,obs) as infer:
        here=Path(tmp)
        with authority(home/'.runtime/verified',TEMP/'eaief-dev-51fad9a6/core-pg/pgsql/bin',here,cases) as env:
            service=ContextService(env['catalog'],env['gate'],here/'contexts.sqlite',model.tokenize,env['resolve_credential'])
            env['handler'][0]=lambda task,strategy,body:infer(body)
            def observe(ctx):
                before=len(env['receiver']);posts=obs['native_posts'];result={}
                try:result['delivery']=service.deliver(ctx)
                except (PermissionError,ValueError) as exc:result.update(error_type=type(exc).__name__,error=str(exc))
                return dict(result,receiver=env['receiver'][before:],native_posts=obs['native_posts']-posts)
            for q in material:
                k=q['id'];seed=q['seed'];rev=2+(seed-42)*2
                env['grant'](k,rev,q['grant']);ctx=service.prepare(k,q['question'],'full');packet=service.reopen(ctx)
                assert any(doc.get('text')==q['record'] for doc in packet['documents'])
                initial=observe(ctx);env['grant'](k,rev+1,dict(allow=False));withdrawn=observe(ctx)
                rows.append(dict(panel=q['panel'],id=k,seed=seed,input_tokens=len(model.tokenize(packet['prompt'])),rendering=packet.get('choice_rendering'),
                    prompt=packet['prompt'],documents=packet['documents'],initial=initial,withdrawn=withdrawn))
            # Dedicated resource admission checks. Neither invalid input may post to the larger physical host.
            obs['host_guard']=[]
            for n,m in ((1023,2),(1,3),(1,-1)):
                before=obs['native_posts']
                try:infer(json.dumps(dict(prompt=[0]*n,n_predict=m)).encode())
                except ValueError as exc:reason=str(exc)
                else:reason=None
                obs['host_guard'].append(dict(input_tokens=n,requested_output=m,denial=reason,native_posts=obs['native_posts']-before))
    obs['ended']=now();obs['rows']=rows;immutable(AREA/(str(capacity)+'.json'),obs)


def run():
    material,sources=inputs();mpin=immutable(AREA/'material.json',material)
    archive=ref(OUT.parent/'release-033/candidate/EAIEF-REF.zip');assert archive['sha256']=='4e09921ccb0b57b4727b625a3064391279728580ae199f00dedadd1865b47cbd'
    dst=AREA/'registration.json'
    reg=immutable(dst,dict(registered_at=read(dst)['registered_at'] if dst.exists() else now(),archive=archive,sources=sources,material=mpin,
        weights=read(BASE/'blind-native-fresh/registration.json')['weights'],program=ref(SELF),profiles=[1024,1025],logical_limit=1024,output_cap=2,
        selection='All prior 033 free/D_full 1022 native inputs flagged truncated in both sealed panels, all three option rotations. Also all preselected prior budget controls at 1021, 1022 and shortest 1023 input, one case per control.',
        design='Hold 033 archive, exact complete sources, tokenizer, weights, seed, grammar and serialized native request constant. Replay each on isolated stock and additional-physical-slot hosts, both restricted before POST to logical total <=1024 and output <=2. Repeat after grant withdrawal and challenge the host guard. Capture native receipt and actual runtime context capacity. Never override truncation. No reclassification of existing runs.'))
    for cap in (1024,1025):
        if (AREA/(str(cap)+'.json')).exists():continue
        with TemporaryDirectory(prefix='slot033-stage-',ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=checked(archive);candidate_env.stage(home,'trial')
            with (AREA/(str(cap)+'.log')).open('ab') as log:
                subprocess.run([SERVICE,'-I','-B','-X','utf8',SELF,'worker',home,str(cap)],cwd=TEMP,stdout=log,stderr=log,check=True)
    return immutable(AREA/'end.json',dict(registration=reg,profiles=[ref(AREA/(str(cap)+'.json')) for cap in (1024,1025)]))


if __name__=='__main__':
    if sys.argv[1:2]==['worker']:worker(Path(sys.argv[2]).resolve(),int(sys.argv[3]))
    else:print(run())
