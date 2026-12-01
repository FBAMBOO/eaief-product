"""Exercise the ordinary native host loaded from a clean installed 034 candidate."""
from contextlib import closing
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_evaluation_choices import TEMP,SERVICE,MODEL,candidate_env
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/'remediation-034/installed-host'
ZIP=OUT.parent/'release-034/candidate/EAIEF-REF.zip'
MEMBER='tests/context/native_model.py'
SELF=Path(__file__).resolve()


def worker(home):
    reg=read(AREA/'registration.json')
    with ZipFile(checked(reg['candidate'])) as z:assert z.read(MEMBER)==(home/MEMBER).read_bytes()
    sys.path[:0]=[str(home/'src'),str(home/'tests/context')]
    from native_model import LocalModel
    import native_model
    from context_fixture import authority
    from eaief.context import ContextService
    assert Path(native_model.__file__).resolve()==home/MEMBER
    weights=LocalModel(home/'.runtime/verified',TEMP/'e3q11-llama',MODEL)
    k='installed-reference-choice';q=reg['question'];record=reg['record'];opts=reg['options']
    case=dict(case=k,question=q,unit='choice',options=list('ABC'),req=dict(tenant='A',scope=k,epoch=4,as_of=18,required=['value']),
              snap=dict(items=[dict(kind='value',text=record,unit='record',scope=k,root='snapshot/'+k,
                                    approved=True,tenant='A',known=1,valid_from=1,valid_until=40)]))
    ports=[];events=[]
    def audit(event,args):
        if event=='subprocess.Popen' and Path(args[0]).name=='llama-server.exe':
            cmd=args[1].split() if isinstance(args[1],str) else args[1]
            ports.append(dict(port=int(cmd[cmd.index('--port')+1]),requested=int(cmd[cmd.index('-c')+1])))
        if event=='http.client.send' and isinstance(args[1],bytes):
            line=args[1].split(b'\r\n',1)[0]
            if line in (b'GET /props HTTP/1.1',b'POST /completion HTTP/1.1'):
                events.append(dict(port=args[0].port,request=line.decode()))
    sys.addaudithook(audit)
    ids=weights.tokenize(r'Filed\nunder A.');lf=weights.tokenize('Filed\nunder A.')
    assert ids!=lf
    rows=[];os.environ.pop('EAIEF_NATIVE_HOST_PROFILE',None)
    with TemporaryDirectory(prefix='034-host-authority-',ignore_cleanup_errors=True) as temp:
        p=Path(temp)
        with authority(home/'.runtime/verified',TEMP/'eaief-dev-51fad9a6/core-pg/pgsql/bin',p,[case]) as env:
            service=ContextService(env['catalog'],env['gate'],p/'contexts.sqlite',weights.tokenize,env['resolve_credential'])
            for i,profile in enumerate(('default','choice-1024-2')):
                if i:os.environ['EAIEF_NATIVE_HOST_PROFILE']=profile
                first=len(events)
                with weights.server() as infer:
                    env['handler'][0]=lambda task,strategy,raw:infer(raw)
                    grant=dict(choice_options=opts,prompt_suffix='',token_budget=1024,output_cap=2,
                               model_options=dict(seed=42,temperature=0,grammar='root ::= [ABC]',stop=['\n']))
                    env['grant'](k,2+i*2,grant)
                    ctx=service.prepare(k,q,'full');packet=service.reopen(ctx);n=len(env['receiver'])
                    result=service.deliver(ctx);sent=env['receiver'][n:]
                    token_ids=weights.tokenize(packet['prompt'])
                    physical_body=dict(sent[0]['body'])
                    padding=weights.tokenize(' A');assert len(padding)==1 and len(token_ids)<1022
                    physical_body['prompt']=token_ids+padding*(1022-len(token_ids))
                    exact=infer(json.dumps(physical_body).encode())
                    env['grant'](k,3+i*2,dict(allow=False));before=len(events)
                    try:service.deliver(ctx)
                    except PermissionError as exc:withdrawn=str(exc)
                    else:raise AssertionError('withdrawal failed')
                    withdrawal_calls=len(events)-before
                    overflow=None
                    if i:
                        before=len(events);physical_body['prompt'].extend(padding)
                        try:infer(json.dumps(physical_body).encode())
                        except ValueError as exc:overflow=dict(reason=str(exc),http_calls=len(events)-before)
                        else:raise AssertionError('host accepted over-budget request')
                port=ports[-1]['port']
                with closing(socket.socket()) as probe:
                    probe.settimeout(.3);closed=probe.connect_ex(('127.0.0.1',port))!=0
                rows.append(dict(profile=profile,resource=ports[-1],closed=closed,prompt=packet['prompt'],documents=packet['documents'],
                    token_ids=token_ids,receiver=sent,response=result,exact_1022=exact,withdrawn=withdrawn,withdrawal_http_calls=withdrawal_calls,
                    refused_1023=overflow,transport=events[first:]))
    immutable(AREA/'observations.json',dict(registration=ref(AREA/'registration.json'),candidate=reg['candidate'],
        weights=weights.weights_sha256,literal_vs_newline=[ids,lf],profiles=rows))


def run():
    dst=AREA/'registration.json'
    reg=immutable(dst,dict(registered_at=read(dst)['registered_at'] if dst.exists() else datetime.now(timezone.utc).isoformat(),
        candidate=ref(ZIP),runner=ref(SELF),question='Which group received the two-line filing note?',
        record=r'Filed\nunder A. The receiving group was Copper.'+'\nSecond line.',options=['Copper','Lime','Blue'],
        method='Clean candidate stage. Ordinary source authorization, ContextService rendering, default or named native host from the installed member. Check exact literal prompt echo, valid 1022+2 probe padded with a registered neutral token, withdrawal, opt-in 1023+2 refusal and listener shutdown.'))
    if not (AREA/'observations.json').exists():
        with TemporaryDirectory(prefix='eaief034-host-',ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,'trial')
            with (AREA/'worker.log').open('ab') as log:
                subprocess.run([SERVICE,'-I','-B','-X','utf8',SELF,'worker',home],cwd=home,stdout=log,stderr=log,check=True)
    return immutable(AREA/'end.json',dict(registration=reg,raw=ref(AREA/'observations.json')))


if __name__=='__main__':
    if sys.argv[1:2]==['worker']:worker(Path(sys.argv[2]).resolve())
    else:print(run())
