"""Replay the preceding panel and run the separate sealed holdout using staged candidate code."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from importlib.util import spec_from_file_location,module_from_spec
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

OPS=Path(__file__).resolve().parent
sys.path.insert(0,str(OPS))
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable
from system_evaluation_choices import SERVICE,TEMP,candidate_env

BASE=OUT.parent/'remediation-032'
DRIVER=OUT.parent/'remediation-031/blind-native-retry/runner.py'
prior=spec_from_file_location('sealed_blind_worker',DRIVER)
engine=module_from_spec(prior);prior.loader.exec_module(engine)


def paths(panel):
    assert panel in ('regression','fresh')
    questions=(OUT.parent/'remediation-031' if panel=='regression' else BASE)/'blind'
    return questions,BASE/('blind-native-'+panel)


def native(home,version,lane,panel):
    engine.PANEL,engine.RUN=paths(panel)
    denied=[BASE/'blind',OUT.parent/'remediation-031/blind']
    def guard(event,args):
        if event=='open' and isinstance(args[0],str):
            path=Path(args[0]).resolve()
            if 'independent-oracles' in path.parts or any(path.is_relative_to(d) for d in denied):
                raise PermissionError('Oracle files are out of scope for native inference')
    sys.addaudithook(guard)
    engine.worker(home,version,lane)


def run(panel):
    source,run_path=paths(panel);public_commit=ref(source/'commitment.json');plan=read(checked(public_commit))
    new_commit=ref(BASE/'blind/commitment.json');new=read(checked(new_commit))
    versions=('032',) if panel=='regression' else ('031','032')
    candidates={v:ref(OUT.parent/f'release-{v}/candidate/EAIEF-REF.zip') for v in versions}
    if panel=='regression':assert new['previous_panel']==public_commit
    else:assert candidates['031']==new['comparator']
    public=checked(plan['public']);questions=read(public);assert len(questions)==18
    run_path.mkdir(parents=True,exist_ok=True);corpus=run_path/'records.sqlite'
    if not corpus.exists():
        with closing(sqlite3.connect(corpus)) as db,db:
            db.execute('CREATE TABLE records(id TEXT PRIMARY KEY,body TEXT NOT NULL)')
            db.executemany('INSERT INTO records VALUES(?,?)',[(q['id'],q['record']) for q in questions])
    path=run_path/'registration.json';reg=immutable(path,dict(registered_at=read(path)['registered_at'] if path.exists() else engine.now(),
        candidates=candidates,public=plan['public'],commitment=public_commit,design=new_commit,source=ref(corpus),
        runner=ref(Path(__file__).resolve()),native_runner=ref(DRIVER),weights=read(checked(plan['original_protocols']['fixed']))['model_sha256'],
        n=216,arms=engine.ARMS,modes=engine.MODES))
    done={}
    for v in versions:
        dest=run_path/v;dest.mkdir(exist_ok=True);summary=dest/'end.json'
        if not summary.exists():
            start_file=dest/'start.json'
            immutable(start_file,dict(registration=reg,started=read(start_file)['started'] if start_file.exists() else engine.now()))
            with TemporaryDirectory(prefix='eaief-032-blind-',ignore_cleanup_errors=True) as tmp:
                home=Path(tmp).resolve();candidate_env.CANDIDATE=checked(candidates[v]);candidate_env.stage(home,'trial')
                shutil.copyfile(public,home/'public.json');shutil.copyfile(corpus,home/'records.sqlite')
                def launch(lane):
                    with (dest/f'lane-{lane}.log').open('ab') as log:
                        subprocess.run([SERVICE,'-I','-B','-X','utf8',Path(__file__).resolve(),'worker',home,v,str(lane),panel],
                                       cwd=TEMP,stdout=log,stderr=log,check=True)
                with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(launch,range(3)))
            dbs=sorted(dest.glob('lane-*.sqlite'));counts=[]
            for file in dbs:
                with closing(sqlite3.connect(file.as_uri()+'?mode=ro',uri=True)) as db:
                    counts.append(db.execute('SELECT count(*) FROM cells').fetchone()[0])
            assert counts==[72,72,72]
            immutable(summary,dict(registration=reg,candidate=candidates[v],started=read(start_file)['started'],ended=engine.now(),raw=[ref(f) for f in dbs]))
        for data in read(summary)['raw']:checked(data)
        done[v]=ref(summary)
    seal=run_path/'end.json'
    return immutable(seal,dict(registration=reg,versions=done,sealed_at=read(seal)['sealed_at'] if seal.exists() else engine.now()))


if __name__=='__main__':
    if sys.argv[1]=='worker':native(Path(sys.argv[2]).resolve(),sys.argv[3],int(sys.argv[4]),sys.argv[5])
    else:print(run(sys.argv[1]))
