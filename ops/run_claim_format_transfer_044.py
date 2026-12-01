"""Conditionally run both arms through the same registered 044 package and original 7B receiver."""
from contextlib import closing
from hashlib import sha256
from itertools import permutations
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

SELF=Path(__file__).resolve()
sys.path.insert(0,str(SELF.parent))
from run_claim_delivery_transfer_042 import bind_host,engine
from verify_system_policy_seal import wire
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/'remediation-044/claim-format-transfer';PANEL=AREA/'panel';NATIVE=AREA/'native'
DEVELOPMENT=AREA.parent/'typed-claims/development-review.json'
RELEASE42=OUT.parent/'remediation-042/transfer-receiver-release.json'
RELEASE43=OUT.parent/'remediation-043/retrieval-projection/receiver-release.json'


def packets():
    c=read(PANEL/'commitment.json');questions=read(checked(c['public']));contracts=read(checked(c['authorized_formats']))
    formats={x['root']:x['contract'] for x in contracts}
    assert len(questions)==24 and len(formats)==6 and len({q['id'] for q in questions})==24
    canonical=sorted(questions[0]['orders'][0])
    assert len(canonical)==len(set(canonical))==3
    family_orders=dict(zip(sorted(formats),permutations(canonical),strict=True))
    for q in questions:
        o=q['overrides'];assert o=={} or o==dict(require_claim_evidence=True) or o==dict(claim_evidence=formats[q['source_root']])
        assert len(q['orders'])==3 and sorted(q['orders'][0])==canonical and all(q['orders'][i]==q['orders'][0][i:]+q['orders'][0][:i] for i in range(3))
        order=list(family_orders[q['source_root']]);q['orders']=[order[i:]+order[:i] for i in range(3)]
        assert len(q['record'])>=1024 and q['record'][640]=='\n'
    calibrated=immutable(PANEL/'aligned-public.json',questions)
    c=dict(c,original_public=c['public'],public=calibrated)
    return c,questions


def design():
    p=AREA/'protocol.json';c,_=packets()
    return immutable(p,dict(registered=read(p)['registered'] if p.exists() else engine.now(),program=ref(SELF),scorer=ref(SELF.with_name('verify_claim_format_transfer_044.py')),
        commitment=ref(PANEL/'commitment.json'),original_order_public=c['original_public'],aligned_order_public=c['public'],
        alignment='Before observing any answers or generations, enumerate all six neutral-option permutations over sorted independently random register roots. All four members of each register now use identical three full order rotations. No source, query, grant, target, or label changes.',
        source_formats=c['authorized_formats'],model=c['descriptor'],gate=DEVELOPMENT.relative_to(OUT.parents[3]).as_posix(),
        gate_field='eligible_for_fresh_blind',prior_receiver_releases=[p.relative_to(OUT.parents[3]).as_posix() for p in [RELEASE42,RELEASE43]],
        expectation=c['criteria'],denominator=288,per_arm_budget=72,parallel_receivers=1,external_usd=0,
        method='Exact registered 044 zip and ordinary prepare/reopen/deliver API both with and without records. One unchanged 036-compatible 7B renderer and model for both arms. Retain source, body, native HTTP bytes, separately observed delivered answer, telemetry, withdrawn-call proof, scopes and evidence.'))


def admit(subject_path=None):
    protocol=design()
    if not DEVELOPMENT.exists():return None
    reviewer=ref(DEVELOPMENT);assessment=read(checked(reviewer));flag=assessment['eligible_for_fresh_blind'];assert type(flag) is bool
    path=AREA/'admission.json'
    if path.exists():
        old=read(path);assert old['development']==reviewer and old['eligible']==flag and old['protocol']==protocol
        return ref(path)
    base=dict(protocol=protocol,development=reviewer,eligible=flag,commitment=ref(PANEL/'commitment.json'))
    if not flag:
        assert not (PANEL/'opened.json').exists();return immutable(path,dict(base,state='locked'))
    if subject_path is None:raise ValueError('Bind the signed development subject to the independent favorable 044 development review')
    subject=ref(subject_path.resolve());g=read(checked(subject));candidate=g['candidate'];checked(candidate)
    active=[assessment];found=False
    while active:
        x=active.pop()
        if isinstance(x,dict):
            if x==subject or x==candidate:found=True;break
            active.extend(x.values())
        elif isinstance(x,list):active.extend(x)
    assert found,'Development review must reference supplied 044 subject or archive'
    return immutable(path,dict(base,state='eligible',subject=subject,candidate=candidate))


def worker(home,lane):
    reg=read(NATIVE/'registration.json');admission=read(checked(reg['admission']));c,public=packets()
    with ZipFile(checked(admission['candidate'])) as z:
        for name in ('src/eaief/context/__init__.py','src/eaief/context/claim_delivery.py','src/eaief/context/choices.py','tests/context/native_model.py','tests/context/context_fixture.py'):
            assert (home/name).read_bytes()==z.read(name)
    def guard(event,args):
        if event=='open' and isinstance(args[0],str):
            p=Path(args[0]).resolve()
            if 'independent-oracles' in p.parts or p.parent==PANEL and p.name in ('oracle.bin','opened.json','release.json'):raise PermissionError('Oracle outside receiver')
    sys.addaudithook(guard);sys.path[:0]=[str(home/'src'),str(home/'tests/context')]
    from context_fixture import authority
    from eaief.context import ContextService
    assert Path(sys.modules['eaief.context'].__file__).resolve()==home/'src/eaief/context/__init__.py'
    profile=read(checked(c['descriptor']));model=bind_host(home,NATIVE)(home/'.runtime/verified',engine.TEMP/'e3q11-llama',Path(read(checked(profile['source']))['cached']))
    subset=sorted(public,key=lambda q:q['id'])[lane::3];assert len(subset)==8
    with closing(sqlite3.connect(NATIVE/f'lane-{lane}.sqlite')) as db,closing(sqlite3.connect(checked(reg['source']).as_uri()+'?mode=ro&immutable=1',uri=True)) as sql,model.server(profile='choice-1024-2') as infer:
        db.execute('create table if not exists cells(id,mode,arm,seed,started,finished,bytes BLOB,sha256,primary key(id,mode,arm,seed))')
        for mode in ('fixed','free'):
            for arm in ('D_full','baseline'):
                batch=[];reads={}
                for q in subset:
                    key=q['id'];queries=[];sql.set_trace_callback(queries.append)
                    if arm=='D_full':
                        material=sql.execute('select body from records where id=?',(key,)).fetchone()[0];text=material[:640] if mode=='fixed' else material
                    else:text='No retrieved records.'
                    sql.set_trace_callback(None);reads[key]=queries
                    batch.append(dict(case=key,question=q['question'],unit='choice',options=list('ABC'),req=dict(tenant='A',scope=key,epoch=4,as_of=18,required=['value']),
                        snap=dict(items=[dict(kind='value',text=text,unit='record',scope=key,root=q['source_root'],approved=True,tenant='A',known=1,valid_from=1,valid_until=40)])))
                with TemporaryDirectory(prefix='eaief-format-authorized-',ignore_cleanup_errors=True) as tmp:
                    loc=Path(tmp).resolve()
                    with authority(home/'.runtime/verified',engine.TEMP/'eaief-dev-51fad9a6/core-pg/pgsql/bin',loc,batch) as env:
                        service=ContextService(env['catalog'],env['gate'],loc/'context.sqlite',model.tokenize,env['resolve_credential'])
                        for q in subset:
                            key=q['id']
                            for i,options in enumerate(q['orders']):
                                coords=(key,mode,arm,i+42)
                                if db.execute('select 1 from cells where id=? and mode=? and arm=? and seed=?',coords).fetchone():continue
                                grant=dict(prompt_suffix='',choice_options=options,token_budget=1024,output_cap=2,
                                    model_options=dict(seed=i+42,temperature=0,grammar='root ::= [ABC]',stop=['\n']),**q['overrides'])
                                began=engine.now();env['grant'](key,2+i*2,grant);handle=service.prepare(key,q['question'],'full');ctx=service.reopen(handle)
                                seen=[]
                                def observe(identifier,strategy,body):
                                    assert identifier==key and strategy=='full'
                                    response=infer(body);seen.append((body,json.dumps(response).encode()));return response
                                env['handler'][0]=observe;n=len(env['receiver']);returned=service.deliver(handle);(request,response),=seen
                                assert len(env['receiver'])==n+1 and env['receiver'][-1]['sha256']==returned['body_sha256']==sha256(request).hexdigest()
                                env['grant'](key,3+2*i,dict(allow=False))
                                try:service.deliver(handle)
                                except PermissionError:pass
                                else:raise AssertionError('Withdrawn account emitted another returned decision')
                                assert len(env['receiver'])==n+1 and len(seen)==1
                                raw=wire(dict(id=key,mode=mode,arm=arm,seed=i+42,grant=grant,options=options,source_queries=reads[key],documents=ctx['documents'],prompt=ctx['prompt'],
                                    request_utf8=request.decode(),native_response_utf8=response.decode(),native_response_sha256=sha256(response).hexdigest(),receiver=env['receiver'][-1],
                                    caller=returned,withdrawn_denied=True,received_once=True))
                                with db:db.execute('insert into cells values(?,?,?,?,?,?,?,?)',(*coords,began,engine.now(),raw,sha256(raw).hexdigest()))


def run():
    gate=read(AREA/'admission.json');assert gate['eligible'] is True and read(checked(gate['development']))['eligible_for_fresh_blind'] is True
    protocol=design();assert gate['protocol']==protocol;checked(gate['subject']);checked(gate['candidate'])
    if (NATIVE/'end.json').exists():return ref(NATIVE/'end.json')
    feeds=[ref(RELEASE42),ref(RELEASE43)]
    ps=subprocess.run(['tasklist.exe','/FI','IMAGENAME eq llama-server.exe','/FO','CSV','/NH'],capture_output=True,check=True)
    assert b'llama-server.exe' not in ps.stdout.lower(),'Wait for currently running native service'
    c,questions=packets();NATIVE.mkdir(exist_ok=True);source=NATIVE/'records.sqlite';expected={q['id']:q['record'] for q in questions}
    with closing(sqlite3.connect(source)) as db,db:
        db.execute('create table if not exists records(id text primary key,body text not null)')
        if not db.execute('select 1 from records limit 1').fetchone():db.executemany('insert into records values(?,?)',expected.items())
        assert dict(db.execute('select id,body from records'))==expected
    p=NATIVE/'registration.json';reg=immutable(p,dict(registered=read(p)['registered'] if p.exists() else engine.now(),admission=ref(AREA/'admission.json'),predecessors=feeds,
        candidate=gate['candidate'],source=ref(source),public=c['public'],source_formats=c['authorized_formats'],program=ref(SELF),protocol=protocol,descriptor=c['descriptor']))
    with TemporaryDirectory(prefix='eaief-format-044-',ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();engine.candidate_env.CANDIDATE=checked(gate['candidate']);engine.candidate_env.stage(home,'trial')
        for lane in range(3):
            with (NATIVE/f'lane-{lane}.log').open('ab') as log:
                subprocess.run([engine.SERVICE,'-I','-B','-X','utf8',SELF,'worker',home,str(lane)],stdout=log,stderr=log,cwd=engine.TEMP,check=True)
    files=sorted(NATIVE.glob('lane-*.sqlite'));assert len(files)==3
    for f in files:
        with closing(sqlite3.connect(f.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:assert db.execute('select count(*) from cells').fetchone()==(96,)
    return immutable(NATIVE/'end.json',dict(registration=reg,sealed_at=engine.now(),native_model_generations=288,raw=[ref(f) for f in files]))


if __name__=='__main__':
    os.environ['EAIEF_NATIVE_HOST_PROFILE']='choice-1024-2'
    if sys.argv[1:]==['design']:print(design())
    elif sys.argv[1:2]==['admit']:print(admit(Path(sys.argv[2]) if len(sys.argv)==3 else None))
    elif sys.argv[1:]==['run']:print(run())
    elif sys.argv[1:2]==['worker']:worker(Path(sys.argv[2]).resolve(),int(sys.argv[3]))
