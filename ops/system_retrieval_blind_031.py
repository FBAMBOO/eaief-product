"""Run blinded source-present and no-retrieval decisions through separately staged product archives."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_evaluation_choices import TEMP,SERVICE,MODEL,candidate_env
from verify_system_policy_seal import now,wire
from verify_system_retrieval_seal_031 import BASE,PANEL
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

RUN=BASE/'blind-native'
VERSIONS=('030','031')
MODES=('fixed','free')
ARMS=('D_full','baseline')


def worker(home,version,lane):
    def guard(event,args):
        if event=='open' and isinstance(args[0],str):
            p=Path(args[0]).resolve()
            if p.is_relative_to(PANEL) or p.name=='retrieval-interference-031.dpapi':
                raise PermissionError('Blind model worker may only read the staged question files')
    sys.addaudithook(guard)
    sys.path[:0]=[str(home/'src'),str(home/'tests/context')]
    from context_fixture import authority
    from native_model import LocalModel
    from eaief.context import ContextService
    import eaief.context
    reg=read(RUN/'registration.json')
    with ZipFile(checked(reg['candidates'][version])) as archive:
        for member in ('src/eaief/context/__init__.py','src/eaief/context/choices.py'):
            assert archive.read(member)==(home/member).read_bytes()
    assert Path(eaief.context.__file__).resolve()==home/'src/eaief/context/__init__.py'
    public=home/'public.json'
    assert sha256(public.read_bytes()).hexdigest()==reg['public']['sha256']
    questions=sorted(read(public),key=lambda q:q['id'])[lane::3]
    weights=LocalModel(home/'.runtime/verified',TEMP/'e3q11-llama',MODEL)
    assert weights.weights_sha256==reg['weights']
    file=RUN/version/f'lane-{lane}.sqlite'
    with closing(sqlite3.connect(file)) as result, closing(sqlite3.connect((home/'records.sqlite').as_uri()+'?mode=ro',uri=True)) as source, weights.server() as infer:
        result.execute('CREATE TABLE IF NOT EXISTS cells(id,mode,arm,seed,started,finished,raw BLOB,sha256, PRIMARY KEY(id,mode,arm,seed))')
        for mode in MODES:
            for arm in ARMS:
                if result.execute('SELECT count(*) FROM cells WHERE mode=? AND arm=?',(mode,arm)).fetchone()[0]==18:
                    continue
                cases=[];materials={}
                for q in questions:
                    statements=[];source.set_trace_callback(statements.append)
                    if arm=='D_full':
                        original=source.execute('SELECT body FROM records WHERE id=?',(q['id'],)).fetchone()[0]
                        record=original[:640] if mode=='fixed' else original
                    else:record='No retrieved records.'
                    source.set_trace_callback(None)
                    assert len(statements)==int(arm=='D_full')
                    k=q['id'];materials[k]=(record,statements)
                    cases.append(dict(case=k,question=q['question'],unit='choice',options=list('ABC'),
                        req=dict(tenant='A',scope=k,epoch=4,as_of=18,required=['value']),
                        snap=dict(items=[dict(kind='value',text=record,unit='record',scope=k,root='snapshot/'+k,
                             approved=True,tenant='A',known=1,valid_from=1,valid_until=40)])))
                with TemporaryDirectory(prefix='eaief-independent-031-',ignore_cleanup_errors=True) as tmp:
                    local=Path(tmp).resolve();inputs=home/'.runtime/verified'
                    with authority(inputs,TEMP/'eaief-dev-51fad9a6/core-pg/pgsql/bin',local,cases) as env:
                        service=ContextService(env['catalog'],env['gate'],local/'contexts.sqlite',weights.tokenize,env['resolve_credential'])
                        env['handler'][0]=lambda task,strategy,body:infer(body)
                        for q in questions:
                            k=q['id']
                            for order,options in enumerate(q['orders']):
                                seed=42+order;key=(k,mode,arm,seed)
                                if result.execute('SELECT 1 FROM cells WHERE id=? AND mode=? AND arm=? AND seed=?',key).fetchone():continue
                                start=now();grant=dict(prompt_suffix='',choice_options=options,token_budget=1024,output_cap=2,
                                      model_options=dict(seed=seed,temperature=0,grammar='root ::= [ABC]',stop=['\n']))
                                env['grant'](k,2+2*order,grant)
                                context=service.prepare(k,q['question'],'full')
                                packet=service.reopen(context);before=len(env['receiver']);count=len(weights.tokenize(packet['prompt']))
                                delivery=receipt=None
                                try:
                                    delivery=service.deliver(context);receipt=env['receiver'][-1]
                                    assert len(env['receiver'])==before+1
                                except ValueError as error:
                                    assert str(error)=='Context exceeds the authorized token budget' and count+2>1024
                                    assert len(env['receiver'])==before
                                env['grant'](k,3+2*order,dict(allow=False))
                                before=len(env['receiver'])
                                try:service.deliver(context)
                                except PermissionError:denied=True
                                else:denied=False
                                row=dict(id=k,mode=mode,arm=arm,seed=seed,context=context,prompt=packet['prompt'],documents=packet['documents'],
                                    options=options,submitted_tokens=count,statements=materials[k][1],grant=grant,delivery=delivery,receipt=receipt,
                                    withdrawal=dict(denied=denied,before=before,after=len(env['receiver'])))
                                raw=wire(row)
                                with result: result.execute('INSERT INTO cells VALUES(?,?,?,?,?,?,?,?)',(*key,start,now(),raw,sha256(raw).hexdigest()))


def run():
    commit=ref(PANEL/'commitment.json');plan=read(checked(commit));public=checked(plan['public'])
    candidates={v:ref(OUT.parent/f'release-{v}/candidate/EAIEF-REF.zip') for v in VERSIONS}
    assert candidates['030']==plan['comparator'] and candidates['030']['sha256']!=candidates['031']['sha256']
    target=RUN/'registration.json';target.parent.mkdir(parents=True,exist_ok=True)
    corpus=RUN/'records.sqlite'
    if not corpus.exists():
        with closing(sqlite3.connect(corpus)) as db,db:
            db.execute('CREATE TABLE records(id TEXT PRIMARY KEY,body TEXT NOT NULL)')
            db.executemany('INSERT INTO records VALUES(?,?)',[(q['id'],q['record']) for q in read(public)])
    reg=immutable(target,dict(registered_at=read(target)['registered_at'] if target.exists() else now(),candidates=candidates,
         public=plan['public'],commitment=commit,source=ref(corpus),runner=ref(Path(__file__).resolve()),
         weights=read(checked(plan['original_protocols']['fixed']))['model_sha256'],n=216,arms=ARMS,modes=MODES))
    done={}
    for version in VERSIONS:
        dest=RUN/version; dest.mkdir(exist_ok=True)
        summary=dest/'end.json'
        if not summary.exists():
            start=now()
            with TemporaryDirectory(prefix='eaief-031-blind-install-',ignore_cleanup_errors=True) as tmp:
                home=Path(tmp).resolve();candidate_env.CANDIDATE=checked(candidates[version]);candidate_env.stage(home,'trial')
                shutil.copyfile(public,home/'public.json');shutil.copyfile(corpus,home/'records.sqlite')
                def launch(lane):
                    with (dest/f'lane-{lane}.log').open('ab') as log:
                        subprocess.run([SERVICE,'-I','-B','-X','utf8',Path(__file__).resolve(),'worker',home,version,str(lane)],cwd=TEMP,stdout=log,stderr=log,check=True)
                with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(launch,range(3)))
            dbs=sorted(dest.glob('lane-*.sqlite'));counts=[]
            for file in dbs:
                with closing(sqlite3.connect(file.as_uri()+'?mode=ro',uri=True)) as db:
                    counts.append(db.execute('SELECT count(*) FROM cells').fetchone()[0])
            assert counts==[72,72,72]
            immutable(summary,dict(registration=reg,candidate=candidates[version],started=start,ended=now(),raw=[ref(f) for f in dbs]))
        for proof in read(summary)['raw']:checked(proof)
        done[version]=ref(summary)
    seal=RUN/'end.json'
    return immutable(seal,dict(registration=reg,versions=done,sealed_at=read(seal)['sealed_at'] if seal.exists() else now()))


if __name__=='__main__':
    if sys.argv[1:2]==['worker']:worker(Path(sys.argv[2]).resolve(),sys.argv[3],int(sys.argv[4]))
    else:print(run())
