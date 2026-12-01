"""Run the preregistered alternative-weight holdout through the released product when admitted."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

OPS=Path(__file__).resolve().parent
sys.path.insert(0,str(OPS))
import system_retrieval_blind_032 as old
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/'remediation-033/model-1p5';PANEL=BASE/'blind';RUN=BASE/'blind-native'


def native(home,lane):
    r=read(RUN/'registration.json');supply=read(checked(r['supply']));weight=Path(supply['cached'])
    verified=home/'.runtime/verified';override=home/f'trial-supply-{lane}'
    for relative,source in [('E3/supply/evidence/native/release-sources.json',verified/'E3/supply/evidence/native/release-sources.json'),
                            ('E2/context/evidence/prereg.json',checked(r['descriptor']))]:
        target=override/relative;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target)
    sys.path.insert(0,str(home/'tests/context'));import native_model
    class AdmittedModel(native_model.LocalModel):
        def __init__(self,inputs,runtime,stock):
            assert inputs==verified and stock.name=='qwen2.5-0.5b-instruct-q4_k_m.gguf'
            super().__init__(override,runtime,weight);assert self.weights_sha256==r['weights']
    native_model.LocalModel=AdmittedModel
    old.engine.RUN=RUN;old.engine.PANEL=PANEL
    def guard(event,args):
        if event=='open' and isinstance(args[0],str) and 'independent-oracles' in Path(args[0]).parts:
            raise PermissionError('Alternative weight receives the public panel only')
    sys.addaudithook(guard)
    checked(r['worker'])
    code=(RUN/'worker.py').read_bytes()
    func={**vars(old.engine),'RUN':RUN,'PANEL':PANEL}
    exec(compile(code,str(RUN/'worker.py'),'exec'),func)
    func['worker'](home,'033',lane)


def run():
    from inspect import getsource
    commitment=ref(PANEL/'commitment.json');plan=read(checked(commitment));window=ref(PANEL/'diagnostic-window.json')
    directive=read(checked(window));assert directive['original_commitment']==commitment and directive['model_sha256']==plan['model_sha256']
    public=checked(plan['public']);qs=read(public);assert len(qs)==24
    RUN.mkdir(parents=True,exist_ok=True);corpus=RUN/'records.sqlite'
    if not corpus.exists():
        with closing(sqlite3.connect(corpus)) as db,db:
            db.execute('create table records(id text primary key,body text not null)')
            db.executemany('insert into records values(?,?)',[(q['id'],q['record']) for q in qs])
    # Correct the old fixed six-cases-per-lane resume count for this new eight-case lane.
    source=getsource(old.engine.worker);old_stop='fetchone()[0]==18:';assert source.count(old_stop)==1
    code=source.replace(old_stop,'fetchone()[0]==len(questions)*3:').encode();worker=RUN/'worker.py'
    if not worker.exists():worker.write_bytes(code)
    assert worker.read_bytes()==code
    p=RUN/'registration.json';reg=immutable(p,dict(registered_at=read(p)['registered_at'] if p.exists() else old.engine.now(),
        candidates={'033':plan['candidate']},public=plan['public'],commitment=commitment,source=ref(corpus),runner=ref(Path(__file__).resolve()),
        worker=ref(worker),worker_origin=ref(old.DRIVER),weights=plan['model_sha256'],supply=plan['supply'],descriptor=plan['trial_weight'],
        supplemental_window=window,n=288,arms=old.engine.ARMS,modes=old.engine.MODES))
    out=RUN/'033';out.mkdir(exist_ok=True);summary=out/'end.json';start=out/'start.json'
    if not summary.exists():
        immutable(start,dict(registration=reg,started=read(start)['started'] if start.exists() else old.engine.now()))
        with TemporaryDirectory(prefix='eaief-1p5-holdout-',ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();old.candidate_env.CANDIDATE=checked(plan['candidate']);old.candidate_env.stage(home,'trial')
            shutil.copyfile(corpus,home/'records.sqlite');shutil.copyfile(public,home/'public.json')
            def launch(i):
                with (out/f'lane-{i}.log').open('ab') as log:
                    subprocess.run([old.SERVICE,'-I','-B','-X','utf8',Path(__file__).resolve(),'worker',home,str(i)],cwd=old.TEMP,stdout=log,stderr=log,check=True)
            with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(launch,range(3)))
        dbs=sorted(out.glob('lane-*.sqlite'));counts=[]
        for file in dbs:
            with closing(sqlite3.connect(file.as_uri()+'?mode=ro',uri=True)) as db:counts.append(db.execute('select count(*) from cells').fetchone()[0])
        assert counts==[96,96,96]
        immutable(summary,dict(registration=reg,candidate=plan['candidate'],started=read(start)['started'],ended=old.engine.now(),raw=[ref(f) for f in dbs]))
    seal=RUN/'end.json'
    return immutable(seal,dict(registration=reg,versions={'033':ref(summary)},sealed_at=read(seal)['sealed_at'] if seal.exists() else old.engine.now()))


if __name__=='__main__':
    if sys.argv[1:2]==['worker']:native(Path(sys.argv[2]).resolve(),int(sys.argv[3]))
    else:print(run())
