"""Install the 043 subject and replay a native answer only after exact 042 request equality."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

SELF = Path(__file__).resolve()
sys.path.insert(0, str(SELF.parent))
from run_claim_delivery_transfer_042 import BASE as PRIOR, bind_host, engine
from verify_system_policy_seal import wire
from verify_system_reuse import checked, read, ref
from verify_system_root_causes_025 import immutable

AREA = PRIOR.parent.parent / 'remediation-043/claim-lifecycle'
TRIAL = AREA / 'transfer-replay-001'
NATIVE = PRIOR / 'native'


def register():
    path = TRIAL / 'registration.json'
    if path.exists():
        registration = read(path)
        for key in ('program','verifier','subject','candidate','commitment','prior_design','prior_subject'):
            checked(registration[key])
        return ref(path)
    subject = ref(AREA/'subject.json')
    candidate = ref(AREA/'candidate/EAIEF-REF.zip')
    assert subject['sha256'] == 'b7ffb1ff995ef83a38249f2d516d006345b347d52defc8ccde8c840959fab065'
    assert candidate['sha256'] == '52661a3b3cf659bd282b4f769d52bb51eb530393af662d83c57707507a5e9441'
    first = []
    for p in NATIVE.glob('lane-*.sqlite'):
        with closing(sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True)) as db:
            if db.execute("select 1 from sqlite_master where type='table' and name='cells'").fetchone():
                first.extend(r[0] for r in db.execute('select finished from cells'))
    opened = (PRIOR/'panel/opened.json').exists()
    return immutable(path,dict(registered_at=engine.now(),id='CLAIM-LIFECYCLE-043-TRANSFER-001',program=ref(SELF),
        verifier=ref(SELF.with_name('verify_claim_lifecycle_transfer_043.py')),subject=subject,candidate=candidate,
        commitment=ref(PRIOR/'panel/commitment.json'),prior_design=ref(PRIOR/'protocol.json'),prior_subject=ref(PRIOR/'subject.json'),
        prior_observations_at_registration=len(first),oracle_open_at_registration=opened,
        design='Prospective linked analysis only if both 043 candidate and both programs were bound before the earliest original model observation; otherwise regression. All 48 committed cases, 3 rotations, 2 arms, 2 budgets, 576 outcomes. No new model generation or change to the original study.',
        criteria='Keep the 042 raw target and caller target, seed 9246 and 10000 paired six-family bootstrap draws (249/9749); lower >= -0.05 per budget. Audit incorrect unsupported asserts, unsupported fallback, correct withheld, model mistakes withheld, and same/different proven positive coverage separately. Reinstall the exact signed-off ZIP, read genuine source and catalog grants, reproduce every token/body byte and raw HTTP answer, inspect actual return and test withdrawal at each key.'))


def prior_rows():
    end = read(NATIVE/'end.json')
    rows = {}
    for p in end['raw']:
        with closing(sqlite3.connect(checked(p).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            for i,m,a,s,started,finished,raw,h in db.execute('select * from cells'):
                assert sha256(raw).hexdigest() == h and (i,m,a,s) not in rows
                rows[i,m,a,s] = (json.loads(raw),h,started,finished)
    assert len(rows) == 576
    return rows


def worker(home, lane):
    reg=read(TRIAL/'registration.json')
    with ZipFile(checked(reg['candidate'])) as archive:
        for name in ('src/eaief/context/__init__.py','src/eaief/context/claim_delivery.py','src/eaief/context/choices.py','tests/context/context_fixture.py'):
            assert (home/name).read_bytes()==archive.read(name)
    def reject_oracle(event,args):
        if event=='open' and isinstance(args[0],str):
            p=Path(args[0]).resolve()
            if 'independent-oracles' in p.parts or (p.parent==PRIOR/'panel' and p.name in ('opened.json','oracle.bin','release.json')):
                raise PermissionError('Answer authority outside delivery replay')
    sys.addaudithook(reject_oracle)
    sys.path[:0]=[str(home/'src'),str(home/'tests/context')]
    from context_fixture import authority
    from eaief.context import ContextService
    assert Path(sys.modules['eaief.context'].__file__).resolve()==home/'src/eaief/context/__init__.py'
    c=read(checked(reg['commitment'])); profile=read(checked(c['descriptor']))
    model=bind_host(home)(home/'.runtime/verified',engine.TEMP/'e3q11-llama',Path(read(checked(profile['source']))['cached']))
    rows=prior_rows();questions=sorted(read(checked(c['public'])),key=lambda q:q['id'])[lane::3]
    origin=read(checked(read(NATIVE/'end.json')['registration']))
    with closing(sqlite3.connect(checked(origin['source']).as_uri()+'?mode=ro&immutable=1',uri=True)) as source,closing(sqlite3.connect(TRIAL/f'lane-{lane}.sqlite')) as out:
        out.execute('create table if not exists cells(id,mode,arm,seed,bytes BLOB,sha256,primary key(id,mode,arm,seed))')
        for mode in ('fixed','free'):
            for arm in ('D_full','baseline'):
                cases=[]; queries={}
                for q in questions:
                    task=q['id'];statements=[];source.set_trace_callback(statements.append)
                    if arm=='D_full':
                        body=source.execute('select body from records where id=?',(task,)).fetchone()[0];assert body==q['record']
                        text=body[:640] if mode=='fixed' else body
                    else:text='No retrieved records.'
                    source.set_trace_callback(None);queries[task]=statements
                    cases.append(dict(case=task,question=q['question'],unit='choice',options=list('ABC'),
                        req=dict(tenant='A',scope=task,epoch=4,as_of=18,required=['value']),
                        snap=dict(items=[dict(kind='value',text=text,unit='record',scope=task,root='snapshot/'+task,approved=True,tenant='A',known=1,valid_from=1,valid_until=40)])))
                with TemporaryDirectory(prefix='eaief-lifecycle-replay-',ignore_cleanup_errors=True) as tmp:
                    local=Path(tmp).resolve()
                    with authority(home/'.runtime/verified',engine.TEMP/'eaief-dev-51fad9a6/core-pg/pgsql/bin',local,cases) as env:
                        svc=ContextService(env['catalog'],env['gate'],local/'contexts.sqlite',model.tokenize,env['resolve_credential'])
                        for q in questions:
                            task=q['id']
                            for i,options in enumerate(q['orders']):
                                k=task,mode,arm,i+42
                                if out.execute('select 1 from cells where id=? and mode=? and arm=? and seed=?',k).fetchone():continue
                                old,old_sha,_,_=rows[k];grant=old['submitted_grant'];obs=old['receiver_observation']
                                assert grant['choice_options']==options and grant.get('claim_evidence')==q['claim_evidence']
                                env['grant'](task,2+2*i,grant);handle=svc.prepare(task,q['question'],'full');packet=svc.reopen(handle)
                                assert packet['prompt']==old['prompt']
                                for d0,d1 in zip(old['documents'],packet['documents'],strict=True):
                                    assert all(d0[key]==d1[key] for key in ('root','text','source_sha256','tenant','scope'))
                                exact=wire(obs['body']);old_response=obs['http_response_utf8'].encode()
                                assert sha256(exact).hexdigest()==obs['body_sha256'] and sha256(old_response).hexdigest()==obs['http_response_sha256']
                                seen=[]
                                def replay(t,strategy,body):
                                    assert (t,strategy,body)==(task,'full',exact)
                                    seen.append(bytes(body));return json.loads(old_response)
                                env['handler'][0]=replay;before=len(env['receiver']);ret=svc.deliver(handle)
                                assert seen==[exact] and len(env['receiver'])==before+1 and ret['body_sha256']==obs['body_sha256']
                                env['grant'](task,3+2*i,dict(allow=False))
                                try:svc.deliver(handle)
                                except PermissionError:pass
                                else:raise AssertionError('Revoked replay request reached receiver')
                                assert len(seen)==1 and len(env['receiver'])==before+1
                                data=wire(dict(id=task,mode=mode,arm=arm,seed=i+42,source_queries=queries[task],prior_row=old_sha,documents=packet['documents'],
                                    prompt_sha256=sha256(packet['prompt'].encode()).hexdigest(),request_utf8=seen[0].decode(),native_response_utf8=old_response.decode(),
                                    actual_raw_sha256=sha256(old_response).hexdigest(),returned=ret,withdrawn_denied=True,received_once=True))
                                with out:out.execute('insert into cells values(?,?,?,?,?,?)',(*k,data,sha256(data).hexdigest()))


def run():
    reg=register();plan=read(checked(reg));origin=ref(NATIVE/'end.json');end=TRIAL/'end.json'
    if end.exists():return ref(end)
    with TemporaryDirectory(prefix='eaief-fresh-lifecycle-043-',ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();engine.candidate_env.CANDIDATE=checked(plan['candidate']);engine.candidate_env.stage(home,'trial')
        for i in range(3):
            with (TRIAL/f'lane-{i}.log').open('ab') as log:
                subprocess.run([engine.SERVICE,'-I','-B','-X','utf8',SELF,'worker',home,str(i)],cwd=engine.TEMP,stdout=log,stderr=log,check=True)
    files=sorted(TRIAL.glob('lane-*.sqlite'));assert len(files)==3
    for p in files:
        with closing(sqlite3.connect(p.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:assert db.execute('select count(*) from cells').fetchone()==(192,)
    return immutable(end,dict(registration=reg,parent_native=origin,actual_replayed=576,new_native_inferences=0,raw=[ref(p) for p in files],sealed_at=engine.now()))


if __name__=='__main__':
    if sys.argv[1:]==['register']:print(register())
    elif sys.argv[1:]==['run']:print(run())
    elif sys.argv[1:2]==['worker']:worker(Path(sys.argv[2]).resolve(),int(sys.argv[3]))
