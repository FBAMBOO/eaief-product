"""Stage and execute the source-present/absent wire holdout against both pinned 030 packages."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_retrieval_blind_032 as old
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/'remediation-033/literal-030';PANEL=BASE/'blind';RUN=BASE/'blind-native'


def worker(home,v,i):
    r=read(RUN/'registration.json');member='tests/context/native_model.py'
    with ZipFile(checked(r['candidates'][v])) as z:assert z.read(member)==(home/member).read_bytes()
    old.engine.RUN=RUN;old.engine.PANEL=PANEL
    def guard(event,args):
        if event=='open' and isinstance(args[0],str) and 'independent-oracles' in Path(args[0]).parts:
            raise PermissionError('Native consumer may only read staged public cases')
    sys.addaudithook(guard);old.engine.worker(home,v,i)


def run():
    commit=ref(PANEL/'commitment.json');plan=read(checked(commit));public=checked(plan['public']);qs=read(public)
    assert len(qs)==12
    RUN.mkdir(parents=True,exist_ok=True);corpus=RUN/'records.sqlite'
    if not corpus.exists():
        with closing(sqlite3.connect(corpus)) as db,db:
            db.execute('create table records(id text primary key,body text not null)')
            db.executemany('insert into records values(?,?)',[(q['id'],q['record']) for q in qs])
    p=RUN/'registration.json';reg=immutable(p,dict(registered_at=read(p)['registered_at'] if p.exists() else old.engine.now(),
        candidates=plan['candidates'],public=plan['public'],commitment=commit,source=ref(corpus),runner=ref(Path(__file__).resolve()),
        native_worker=ref(old.DRIVER),weights=plan['model_sha256'],n=144,arms=old.engine.ARMS,modes=old.engine.MODES))
    records={}
    for v,b in plan['candidates'].items():
        out=RUN/v;out.mkdir(exist_ok=True);start=out/'start.json';summary=out/'end.json'
        if not summary.exists():
            immutable(start,dict(registration=reg,started=read(start)['started'] if start.exists() else old.engine.now()))
            with TemporaryDirectory(prefix='eaief-wire-030-',ignore_cleanup_errors=True) as tmp:
                home=Path(tmp).resolve();old.candidate_env.CANDIDATE=checked(b);old.candidate_env.stage(home,'trial')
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
            immutable(summary,dict(registration=reg,candidate=b,started=read(start)['started'],ended=old.engine.now(),raw=[ref(f) for f in dbs]))
        records[v]=ref(summary)
    seal=RUN/'end.json';return immutable(seal,dict(registration=reg,versions=records,sealed_at=read(seal)['sealed_at'] if seal.exists() else old.engine.now()))


if __name__=='__main__':
    if sys.argv[1:2]==['worker']:worker(Path(sys.argv[2]).resolve(),sys.argv[3],int(sys.argv[4]))
    else:print(run())
