"""Build the opt-in, installable reference host and run the registered smoke test on a clean 033 tree."""
from datetime import datetime,timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile,ZipInfo,ZIP_DEFLATED

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_evaluation_choices import TEMP,SERVICE,MODEL,candidate_env
from verify_system_reuse import ROOT,OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()
SRC=ROOT/'integrations/reference-host/choice-1024-2'
BASE=OUT.parent/'remediation-033'
AREA=BASE/'native-context-slot/installable'
ARCHIVE=OUT.parent/'release-033/candidate/EAIEF-REF.zip'
PACKAGE=AREA/'EAIEF-reference-host-choice-033.pyz'
MEMBER='tests/context/native_model.py'
PROFILE='choice-1024-2'
RUNS=('default','environment','parameter')


def build():
    sha=ref(ARCHIVE)
    assert sha['sha256']=='4e09921ccb0b57b4727b625a3064391279728580ae199f00dedadd1865b47cbd'
    with ZipFile(ARCHIVE) as z: original=sha256(z.read(MEMBER)).hexdigest()
    payload=(SRC/'native_model.py').read_bytes()
    manifest=dict(profile=PROFILE,select_parameter="LocalModel.server(profile='choice-1024-2')",
        select_environment='EAIEF_NATIVE_HOST_PROFILE=choice-1024-2',default='legacy',
        logical_total=1024,maximum_output=2,physical_argument=1025,observed_physical_slot=1280,
        base=sha,member=MEMBER,original_sha256=original,installed_sha256=sha256(payload).hexdigest())
    members={'__main__.py':(SRC/'install.py').read_bytes(),'profile.json':json.dumps(manifest,indent=2).encode(),
             'native_model.py':payload,'README.md':(SRC/'README.md').read_bytes()}
    AREA.mkdir(parents=True,exist_ok=True)
    if not PACKAGE.exists():
        with ZipFile(PACKAGE,'x') as z:
            for name,data in sorted(members.items()):
                info=ZipInfo(name,date_time=(2026,1,1,0,0,0));info.compress_type=ZIP_DEFLATED
                z.writestr(info,data)
    with ZipFile(PACKAGE) as z:
        assert set(z.namelist())==set(members) and all(z.read(n)==v for n,v in members.items())
    return ref(PACKAGE)


def worker(home):
    reg=read(AREA/'registration.json')
    assert ref(PACKAGE)==reg['component']
    with ZipFile(PACKAGE) as z:
        manifest=json.loads(z.read('profile.json'));assert (home/MEMBER).read_bytes()==z.read('native_model.py')
    sys.path[:0]=[str(home/'src'),str(home/'tests/context')]
    from context_fixture import authority
    from native_model import LocalModel
    from eaief.context import ContextService
    import native_model
    assert Path(native_model.__file__).resolve()==home/MEMBER
    weights=LocalModel(home/'.runtime/verified',TEMP/'e3q11-llama',MODEL)
    controls=[q for q in read(checked(reg['material'])) if q['panel']=='budget' and q['id'] in reg['controls']]
    by_id={q['id']:q for q in controls};assert len(by_id)==2
    cases=[]
    for k,q in by_id.items():
        cases.append(dict(case=k,question=q['question'],unit='choice',options=list('ABC'),
            req=dict(tenant='A',scope=k,epoch=4,as_of=18,required=['value']),
            snap=dict(items=[dict(kind='value',text=q['record'],unit='record',scope=k,root='snapshot/'+k,
                                  approved=True,tenant='A',known=1,valid_from=1,valid_until=40)])))
    sends=[]
    def audit(event,args):
        if event=='http.client.send' and isinstance(args[1],bytes):
            first=args[1].split(b'\r\n',1)[0]
            if first in (b'GET /props HTTP/1.1',b'POST /completion HTTP/1.1'):
                sends.append(dict(port=args[0].port,line=first.decode()))
    sys.addaudithook(audit)
    rows=[]
    for method in RUNS:
        if method=='environment':os.environ['EAIEF_NATIVE_HOST_PROFILE']=PROFILE
        else:os.environ.pop('EAIEF_NATIVE_HOST_PROFILE',None)
        start=len(sends)
        server=weights.server(profile=PROFILE) if method=='parameter' else weights.server()
        with TemporaryDirectory(prefix='choice033-authority-',ignore_cleanup_errors=True) as tmp,server as infer:
            here=Path(tmp)
            with authority(home/'.runtime/verified',TEMP/'eaief-dev-51fad9a6/core-pg/pgsql/bin',here,cases) as env:
                env['handler'][0]=lambda task,strategy,raw:infer(raw)
                svc=ContextService(env['catalog'],env['gate'],here/'contexts.sqlite',weights.tokenize,env['resolve_credential'])
                def observed(fn):
                    n=len(sends);m=len(env['receiver']);result={}
                    try:result['result']=fn()
                    except (ValueError,PermissionError) as exc:result.update(error=str(exc),error_type=type(exc).__name__)
                    return dict(result,transport=sends[n:],receiver=env['receiver'][m:])
                cells=[]
                for k in reg['controls']:
                    q=by_id[k];env['grant'](k,2,q['grant'])
                    ctx=svc.prepare(k,q['question'],'full');opened=svc.reopen(ctx)
                    initial=observed(lambda:svc.deliver(ctx))
                    env['grant'](k,3,dict(allow=False));withdrawal=observed(lambda:svc.deliver(ctx))
                    cells.append(dict(id=k,rendering=opened['choice_rendering'],normal=initial,withdrawn=withdrawal))
                checks=[]
                if method!='default':
                    for n,m in ((1023,2),(1,3)):
                        raw=json.dumps(dict(prompt=[1]*n,n_predict=m)).encode()
                        checks.append(dict(input_tokens=n,output=m,observation=observed(lambda:infer(raw))))
                rows.append(dict(selection=method,transport=sends[start:],cells=cells,direct_host_guard=checks))
    immutable(AREA/'smoke.json',dict(component=reg['component'],archive=reg['archive'],member=MEMBER,
        installed_sha256=manifest['installed_sha256'],weights=weights.weights_sha256,rows=rows,
        schema='Wire events counted from HTTPConnection audit events, restricted to path/method/port. They cover both the product receiver and the physical localhost model endpoint.'))


def run():
    component=build();p=AREA/'registration.json'
    reg=immutable(p,dict(registered_at=read(p)['registered_at'] if p.exists() else datetime.now(timezone.utc).isoformat(),
        program=ref(SELF),component=component,archive=ref(ARCHIVE),
        prior=ref(BASE/'native-context-slot/attempt-002/independent-review.json'),
        material=ref(BASE/'native-context-slot/attempt-002/material.json'),
        controls=['window-4816bdb3dbff','window-b121efb49450'],
        method='Clean stage every inventoried base member. Install the executable component, exercise repeat install. In a new service interpreter call actual installed LocalModel.server() with default, named process environment, then explicit parameter. On each, deliver the exact original 1022+2 request, try shortest 1023+2 source, and repeat each after withdrawal. Count wire POSTs and save unmodified native responses. Challenge opt-in native admission directly before POST. Verify default preserves the original native response flags.'))
    if not (AREA/'end.json').exists():
        with TemporaryDirectory(prefix='eaief-choice033-install-',ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=ARCHIVE;candidate_env.stage(home,'trial')
            cmd=[SERVICE,'-I','-B',PACKAGE,'--archive',ARCHIVE,'--install-root',home]
            install=[json.loads(subprocess.check_output(cmd,cwd=home)) for _ in range(2)]
            immutable(AREA/'install.json',dict(component=component,installation=install))
            with (AREA/'worker.log').open('ab') as log:
                subprocess.run([SERVICE,'-I','-B','-X','utf8',SELF,'worker',home],cwd=home,stdout=log,stderr=log,check=True)
        immutable(AREA/'end.json',dict(registration=reg,installation=ref(AREA/'install.json'),raw=ref(AREA/'smoke.json')))
    data=read(AREA/'end.json')
    assert data['registration']==reg and checked(data['installation']) and checked(data['raw'])
    return ref(AREA/'end.json')


if __name__=='__main__':
    if sys.argv[1:2]==['worker']:worker(Path(sys.argv[2]).resolve())
    else:print(run())
