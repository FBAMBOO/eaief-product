"""Execute the registered merge holdout on independently staged 033 and 034 installations."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_literal_blind_030 as previous
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/'remediation-034';PANEL=BASE/'blind';RUN=BASE/'blind-native'


def worker(home,v,i):
    previous.RUN=RUN;previous.PANEL=PANEL
    if v=='034':os.environ['EAIEF_NATIVE_HOST_PROFILE']='choice-1024-2'
    else:os.environ.pop('EAIEF_NATIVE_HOST_PROFILE',None)
    previous.worker(home,v,i)


def run():
    old=previous.old;commit=ref(PANEL/'commitment.json');plan=read(checked(commit));public=checked(plan['public']);qs=read(public)
    candidates={v:ref(OUT.parent/f'release-{v}/candidate/EAIEF-REF.zip') for v in ('033','034')}
    assert candidates['033']==plan['semantic_parent'] and len(qs)==12
    RUN.mkdir(parents=True,exist_ok=True);corpus=RUN/'records.sqlite'
    if not corpus.exists():
        with closing(sqlite3.connect(corpus)) as db,db:
            db.execute('create table records(id text primary key,body text not null)')
            db.executemany('insert into records values(?,?)',[(q['id'],q['record']) for q in qs])
    p=RUN/'registration.json';reg=immutable(p,dict(registered_at=read(p)['registered_at'] if p.exists() else old.engine.now(),
        candidates=candidates,public=plan['public'],commitment=commit,source=ref(corpus),runner=ref(Path(__file__).resolve()),adapter=ref(Path(previous.__file__)),
        native_worker=ref(old.DRIVER),weights=plan['model_sha256'],n=144,arms=old.engine.ARMS,modes=old.engine.MODES,profile={'033':'legacy','034':'choice-1024-2'}))
    groups={}
    for v in candidates:
        out=RUN/v;out.mkdir(exist_ok=True);summary=out/'end.json';start=out/'start.json'
        if not summary.exists():
            immutable(start,dict(registration=reg,started=read(start)['started'] if start.exists() else old.engine.now()))
            with TemporaryDirectory(prefix='eaief-merge-034-',ignore_cleanup_errors=True) as tmp:
                home=Path(tmp).resolve();old.candidate_env.CANDIDATE=checked(candidates[v]);old.candidate_env.stage(home,'trial')
                shutil.copyfile(public,home/'public.json');shutil.copyfile(corpus,home/'records.sqlite')
                def launch(i):
                    with (out/f'lane-{i}.log').open('ab') as log:
                        subprocess.run([old.SERVICE,'-I','-B','-X','utf8',Path(__file__).resolve(),'worker',home,v,str(i)],
                                       cwd=old.TEMP,stdout=log,stderr=log,check=True)
                with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(launch,range(3)))
            dbs=sorted(out.glob('lane-*.sqlite'));counts=[]
            for f in dbs:
                with closing(sqlite3.connect(f.as_uri()+'?mode=ro',uri=True)) as db:counts.append(db.execute('select count(*) from cells').fetchone()[0])
            assert counts==[48]*3
            immutable(summary,dict(registration=reg,candidate=candidates[v],started=read(start)['started'],ended=old.engine.now(),raw=[ref(f) for f in dbs]))
        groups[v]=ref(summary)
    seal=RUN/'end.json';return immutable(seal,dict(registration=reg,versions=groups,sealed_at=read(seal)['sealed_at'] if seal.exists() else old.engine.now()))


if __name__=='__main__':
    if sys.argv[1:2]==['worker']:worker(Path(sys.argv[2]).resolve(),sys.argv[3],int(sys.argv[4]))
    else:print(run())
