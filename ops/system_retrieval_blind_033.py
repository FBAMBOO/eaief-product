"""Execute the merged archive and its semantic parent on sealed integration panels."""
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
import system_retrieval_blind_032 as prev
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable
from system_evaluation_choices import SERVICE,TEMP,candidate_env

BASE=OUT.parent/'remediation-033'


def paths(panel):
    assert panel in ('regression','fresh')
    return (OUT.parent/'remediation-032' if panel=='regression' else BASE)/'blind',BASE/('blind-native-'+panel)


def native(home,v,lane,panel):
    prev.paths=paths
    prev.BASE=BASE
    prev.native(home,v,lane,panel)


def run(panel):
    source,run_path=paths(panel);commit=ref(source/'commitment.json');plan=read(checked(commit))
    design=ref(BASE/'blind/commitment.json');new=read(checked(design))
    if panel=='regression':assert new['prior_panel']==commit
    public=checked(plan['public']);qs=read(public);n=len(qs);assert n==(18 if panel=='regression' else 12)
    versions=('033',) if panel=='regression' else ('031','033')
    candidates={v:ref(OUT.parent/f'release-{v}/candidate/EAIEF-REF.zip') for v in versions}
    if panel=='fresh':assert candidates['031']==new['source_of_semantics']
    run_path.mkdir(parents=True,exist_ok=True);corpus=run_path/'records.sqlite'
    if not corpus.exists():
        with closing(sqlite3.connect(corpus)) as db,db:
            db.execute('create table records(id text primary key,body text not null)')
            db.executemany('insert into records values(?,?)',[(q['id'],q['record']) for q in qs])
    path=run_path/'registration.json';reg=immutable(path,dict(registered_at=read(path)['registered_at'] if path.exists() else prev.engine.now(),
        candidates=candidates,public=plan['public'],commitment=commit,design=design,source=ref(corpus),
        runner=ref(Path(__file__).resolve()),native_runner=ref(prev.DRIVER),worker_adapter=ref(Path(prev.__file__)),
        weights=read(checked(plan['original_protocols']['fixed']))['model_sha256'],n=n*12,arms=prev.engine.ARMS,modes=prev.engine.MODES))
    done={}
    for v in versions:
        dest=run_path/v;dest.mkdir(exist_ok=True);summary=dest/'end.json';start=dest/'start.json'
        if not summary.exists():
            immutable(start,dict(registration=reg,started=read(start)['started'] if start.exists() else prev.engine.now()))
            with TemporaryDirectory(prefix='eaief-033-blind-',ignore_cleanup_errors=True) as tmp:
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
                    counts.append(db.execute('select count(*) from cells').fetchone()[0])
            assert counts==[n*4]*3
            immutable(summary,dict(registration=reg,candidate=candidates[v],started=read(start)['started'],ended=prev.engine.now(),raw=[ref(f) for f in dbs]))
        for r in read(summary)['raw']:checked(r)
        done[v]=ref(summary)
    seal=run_path/'end.json'
    return immutable(seal,dict(registration=reg,versions=done,sealed_at=read(seal)['sealed_at'] if seal.exists() else prev.engine.now()))


if __name__=='__main__':
    if sys.argv[1]=='worker':native(Path(sys.argv[2]).resolve(),sys.argv[3],int(sys.argv[4]),sys.argv[5])
    else:print(run(sys.argv[1]))
