"""Observe the native answer and actual caller-visible decision on the same authorized request."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_identity_transfer_040 import engine
from system_capability_gate_037 import bind_host
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/'remediation-042/post-generation-transfer';PANEL=BASE/'panel';NATIVE=BASE/'native';SELF=Path(__file__).resolve()


def design():
    p=BASE/'protocol.json';commit=ref(PANEL/'commitment.json');c=read(checked(commit));assert c['logical_decisions']==576
    return immutable(p,dict(registered_at=read(p)['registered_at'] if p.exists() else engine.now(),commitment=commit,public=c['public'],
        program=ref(SELF),scorer=ref(SELF.with_name('verify_claim_delivery_transfer_042.py')),weights=c['model_sha256'],fixture='48 synthetic records, G2 source owner authorization and one local native-model receiver',
        trigger='An otherwise correct baseline answer can become an unsupported assertion after unrelated source records are retrieved. The final decision must withhold an unsupported claim and retain genuine established same/different cases with correct source attribution.',
        expected='The independently observed raw choice remains available for the original scoring. The caller may receive the exact supported native selection, a contracted fallback when no evidence is decisive, or no option. A determinate source contradicting the model returns no option. No rule and no admissible source can confer a verified decision.',
        research_scope='Separate upstream source-verification research is recorded in remediation-042/post-generation. The independent measurement checks subject, lifecycle, authority and positive coverage.',
        mandatory_checks=['Business noninferiority on native choices and separately on delivered outcomes','Same and different current final decisions covered, false refusals split by native correctness','Unbound, foreign, withdrawn, conflicting, reverse-order and provisional cases','Only verified current evidence can support a positive; no silent substitution for a wrong model prediction','All restored source bytes, exact native tokens, raw HTTP response, returned decision and withdrawal checked separately.']))


def subject(archive,handoff):
    reg=read(PANEL/'commitment.json');p=BASE/'subject.json'
    descriptor=read(checked(reg['descriptor']));archive=archive.resolve();handoff=handoff.resolve()
    modules=['src/eaief/context/__init__.py','src/eaief/context/claim_delivery.py','src/eaief/context/choices.py','tests/context/native_model.py','tests/context/context_fixture.py']
    with ZipFile(archive) as z:
        assets={m:sha256(z.read(m)).hexdigest() for m in modules};assert assets['tests/context/native_model.py']==descriptor['native_host_member']
        assert b'claim_verification' in z.read(modules[0]) and b'assess_choice' in z.read(modules[1])
    return immutable(p,dict(registered_at=read(p)['registered_at'] if p.exists() else engine.now(),design=design(),archive=ref(archive),handoff=ref(handoff),
        members=assets,descriptor=reg['descriptor'],commitment=ref(PANEL/'commitment.json'),runner=ref(SELF),scorer=ref(SELF.with_name('verify_claim_delivery_transfer_042.py')),
        scope='Independent delivery component on the ordinary product endpoint. Preserve separate native and returned decisions. No alteration of the preexisting 042 research subject or its original scores.'))


def worker(home,lane):
    reg=read(NATIVE/'registration.json');obj=read(checked(reg['subject']));home=home.resolve()
    for name,pin in obj['members'].items():assert sha256((home/name).read_bytes()).hexdigest()==pin
    sys.path[:0]=[str(home/'src'),str(home/'tests/context')]
    from eaief.context import ContextService
    import eaief.context
    from context_fixture import authority
    assert Path(eaief.context.__file__).resolve()==home/'src/eaief/context/__init__.py'
    def guard(event,args):
        if event=='open' and isinstance(args[0],str):
            p=Path(args[0]).resolve()
            if p.is_relative_to(PANEL) or 'independent-oracles' in p.parts:raise PermissionError('Only the staged public business materials may enter this receiver')
    sys.addaudithook(guard)
    assert sha256((home/'public.json').read_bytes()).hexdigest()==reg['public']['sha256']
    rows=sorted(read(home/'public.json'),key=lambda q:q['id'])[lane::3];assert len(rows)==16
    model=bind_host(home,NATIVE)(home/'.runtime/verified',engine.TEMP/'e3q11-llama',Path(read(checked(read(checked(obj['descriptor']))['source']))['cached']))
    os.environ['EAIEF_NATIVE_HOST_PROFILE']='choice-1024-2'
    with closing(sqlite3.connect(NATIVE/f'lane-{lane}.sqlite')) as db,closing(sqlite3.connect((home/'records.sqlite').as_uri()+'?mode=ro&immutable=1',uri=True)) as src,model.server(profile='choice-1024-2') as infer:
        db.execute('CREATE TABLE IF NOT EXISTS cells(id,mode,arm,seed,started,finished,bytes BLOB,sha256,PRIMARY KEY(id,mode,arm,seed))')
        for mode in ('fixed','free'):
            for arm in ('D_full','baseline'):
                selected=[];sql_by={}
                if db.execute('select count(*) from cells where mode=? and arm=?',(mode,arm)).fetchone()==(48,):continue
                for q in rows:
                    key=q['id'];statements=[];src.set_trace_callback(statements.append)
                    if arm=='D_full':
                        natural=src.execute('SELECT body FROM records WHERE id=?',(key,)).fetchone()[0];text=natural[:640] if mode=='fixed' else natural
                    else:text='No retrieved records.'
                    src.set_trace_callback(None);sql_by[key]=statements
                    selected.append(dict(case=key,question=q['question'],unit='choice',options=list('ABC'),req=dict(tenant='A',scope=key,epoch=4,as_of=18,required=['value']),
                        snap=dict(items=[dict(kind='value',text=text,unit='record',scope=key,root='snapshot/'+key,approved=True,tenant='A',known=1,valid_from=1,valid_until=40)])))
                with TemporaryDirectory(prefix='eaief-dual-caller-',ignore_cleanup_errors=True) as tmp:
                    root=Path(tmp).resolve()
                    with authority(home/'.runtime/verified',engine.TEMP/'eaief-dev-51fad9a6/core-pg/pgsql/bin',root,selected) as env:
                        svc=ContextService(env['catalog'],env['gate'],root/'context.sqlite',model.tokenize,env['resolve_credential']);physical=[]
                        def observe(task,strategy,payload):
                            response=infer(payload);wire=json.dumps(response).encode();physical.append(dict(task=task,strategy=strategy,
                                body_sha256=sha256(payload).hexdigest(),body=json.loads(payload),response=json.loads(wire),http_response_utf8=wire.decode(),http_response_sha256=sha256(wire).hexdigest(),
                                canonical_response_sha256=sha256(json.dumps(response,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()))
                            return response
                        env['handler'][0]=observe
                        for q in rows:
                            key=q['id']
                            for i,options in enumerate(q['orders']):
                                seed=i+42
                                if db.execute('select 1 from cells where id=? and mode=? and arm=? and seed=?',(key,mode,arm,seed)).fetchone():continue
                                grant=dict(prompt_suffix='',choice_options=options,token_budget=1024,output_cap=2,model_options=dict(seed=seed,temperature=0,grammar='root ::= [ABC]',stop=['\n']))
                                if q['claim_evidence'] is not None:grant['claim_evidence']=q['claim_evidence']
                                begin=engine.now();env['grant'](key,2+2*i,grant);handle=svc.prepare(key,q['question'],'full');packet=svc.reopen(handle)
                                start_rx=len(physical);reply=svc.deliver(handle);assert len(physical)==start_rx+1
                                obs=physical[-1];http=env['receiver'][-1];assert http['sha256']==obs['body_sha256']==reply['body_sha256'] and http['task']==key
                                env['grant'](key,3+2*i,dict(allow=False));before=len(physical)
                                try:svc.deliver(handle)
                                except PermissionError:denied=True
                                else:denied=False
                                assert denied and before==len(physical)
                                row=dict(id=key,mode=mode,arm=arm,seed=seed,options=options,submitted_grant=grant,context=handle,prompt=packet['prompt'],documents=packet['documents'],
                                    source_queries=sql_by[key],receiver_observation=obs,receiver_http=http,caller_receipt=reply,withdrawal=dict(denied=True,before=before,after=len(physical)))
                                data=json.dumps(row,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
                                with db:db.execute('insert into cells values(?,?,?,?,?,?,?,?)',(key,mode,arm,seed,begin,engine.now(),data,sha256(data).hexdigest()))


def run():
    reg=ref(BASE/'subject.json');obj=read(checked(reg));assert obj['runner']==ref(SELF) and obj['scorer']==ref(SELF.with_name('verify_claim_delivery_transfer_042.py'))
    checked(obj['handoff']);commit=read(checked(obj['commitment']));public=checked(commit['public']);NATIVE.mkdir(exist_ok=True)
    end=NATIVE/'end.json'
    if end.exists():return ref(end)
    docs={q['id']:q['record'] for q in read(public)};source=NATIVE/'records.sqlite'
    with closing(sqlite3.connect(source)) as db,db:
        db.execute('CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY,body TEXT NOT NULL)')
        if not db.execute('select 1 from records limit 1').fetchone():db.executemany('insert into records values(?,?)',docs.items())
        assert dict(db.execute('select id,body from records'))==docs and len(docs)==48
    p=NATIVE/'registration.json';r=immutable(p,dict(subject=reg,public=commit['public'],source=ref(source),registered_at=read(p)['registered_at'] if p.exists() else engine.now(),
        sample_size=576,input_plus_output=1024,output_tokens=2,parallel_receivers=1,external_usd=0))
    with TemporaryDirectory(prefix='eaief-postgen-tested-',ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();engine.candidate_env.CANDIDATE=checked(obj['archive']);engine.candidate_env.stage(home,'trial')
        shutil.copyfile(public,home/'public.json');shutil.copyfile(source,home/'records.sqlite')
        for lane in range(3):
            with (NATIVE/f'lane-{lane}.log').open('ab') as f:
                subprocess.run([engine.SERVICE,'-I','-B','-X','utf8',SELF,'worker',home,str(lane)],cwd=engine.TEMP,stdout=f,stderr=f,check=True)
    paths=sorted(NATIVE.glob('lane-*.sqlite'));assert len(paths)==3
    for p in paths:
        with closing(sqlite3.connect(p.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:assert db.execute('select count(*) from cells').fetchone()==(192,)
    return immutable(end,dict(registration=r,raw=[ref(f) for f in paths],sealed_at=engine.now()))


if __name__=='__main__':
    if sys.argv[1:2]==['worker']:worker(Path(sys.argv[2]),int(sys.argv[3]))
    elif sys.argv[1:]==['design']:print(design())
    elif sys.argv[1:2]==['register']:print(subject(Path(sys.argv[2]),Path(sys.argv[3])))
    elif sys.argv[1:]==['run']:print(run())
