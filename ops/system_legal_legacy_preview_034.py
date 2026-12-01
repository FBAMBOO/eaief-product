"""Run two independent cold, authorized reads and previews of a registered legal legacy object."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import parse_qs,urlsplit
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_evaluation_choices import SERVICE,TEMP,candidate_env
from verify_system_reuse import OUT,ROOT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/'remediation-034/ordinary-source-N'
ZIP=OUT.parent/'release-034/candidate/EAIEF-REF.zip'
PRIOR=OUT.parent/'remediation-025/source-acceptance/run-001'
SELF=Path(__file__).resolve()
MEMBERS=('src/eaief/registry/__init__.py','src/eaief/registry/schema.sql')


def stamp():return datetime.now(timezone.utc).isoformat()


def inventory(folder):
    return {p.name:sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir()) if p.is_file()}


def child(home,database,index):
    sys.path.insert(0,str(home/'src'))
    from eaief.registry import TypeRegistry
    import eaief.registry
    reg=read(AREA/'registration.json')
    assert Path(eaief.registry.__file__).resolve()==home/MEMBERS[0]
    with ZipFile(checked(reg['candidate'])) as z:
        assert all((home/n).read_bytes()==z.read(n) for n in MEMBERS)
    origin=database.resolve().as_uri();connections=[]
    def observe(event,args):
        if event=='sqlite3.connect':
            url=urlsplit(str(args[0]))
            connections.append(dict(target_matches=str(args[0]).split('?',1)[0]==origin,mode=parse_qs(url.query).get('mode')))
    sys.addaudithook(observe)
    before=inventory(database.parent);started=stamp()
    registry=TypeRegistry(home/'.runtime/verified/F11/contracts',database,sys.stdin.read().strip())
    source=registry.read(reg['object_id'],1);preview=registry.preview(reg['object_id'],1)
    immutable(AREA/(index+'.json'),dict(registration=ref(AREA/'registration.json'),candidate=reg['candidate'],
        started=started,ended=stamp(),pid=os.getpid(),source=source,preview=preview,connections=connections,
        before=before,after=inventory(database.parent)))


def run():
    previous=ref(PRIOR/'independent-review.json');d=read(checked(previous))
    source,=[p for p in d['sources'] if p['path'].endswith('/native/registry.sqlite')]
    sample,=[p for p in d['sources'] if p['path'].endswith('/native/proposal.json')]
    legacy=read(checked(sample))['input']
    dag=ROOT/'baseline-revisions/CR-F2-005/dispatch/dag.json'
    original=next(n['detail'] for n in read(dag)['nodes'] if n['id']=='SYS-T-AC02-N')
    assert "legal old version read-only migration" in original['assertions']
    dst=AREA/'registration.json'
    reg=immutable(dst,dict(registered_at=read(dst)['registered_at'] if dst.exists() else stamp(),candidate=ref(ZIP),driver=ref(SELF),
        source=source,sample=sample,prior=previous,dag=ref(dag),node='SYS-T-AC02-N',object_id=legacy['id'],
        operation='Ordinary authorized read and read-only v1-to-v2 preview after separate fresh interpreter starts.',
        method='Take a copy of the previously registered legal sample store. Bind a short-lived synthetic operator session for the same actor and refresh only its original read/preview grants and reader records in that copy. Freeze the entire fixture directory inventory. Capture the actual SQLite URI mode of each ordinary product call, source value, complete preview and hashes of all fixture files before/after two cold processes. No migration operation is invoked.'))
    end=AREA/'end.json'
    if end.exists():
        for p in read(end)['raw']:checked(p)
        return ref(end)
    store=AREA/'fixture';store.mkdir(exist_ok=False);db=store/'registry.sqlite'
    shutil.copyfile(checked(source),db)
    token=secrets.token_urlsafe(32);ttl=int(time.time())+3600
    with closing(sqlite3.connect(db)) as conn,conn:
        grant=conn.execute("select tenant,actor,role,environment from session_binding where actor='SIM:operator'").fetchone()
        assert grant==('SIM','SIM:operator','schema_steward','SIM')
        conn.execute('insert into session_binding values (?,?,?,?,?,?)',(sha256(token.encode()).hexdigest(),*grant,ttl))
        assert conn.execute("update resource_grant set expires=? where tenant='SIM' and actor='SIM:operator' and operation in ('migrate','read') and resource=?",
                            (ttl,legacy['id'])).rowcount==2
        assert conn.execute("update ref_reader set expires=? where tenant='SIM' and actor='SIM:operator'",(ttl,)).rowcount>0
    start=stamp();before=inventory(store)
    with TemporaryDirectory(prefix='eaief-034-legacysource-',ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,'trial')
        for key in ('cold-1','cold-2'):
            with (AREA/(key+'.log')).open('ab') as stream:
                subprocess.run([SERVICE,'-I','-B','-X','utf8',SELF,'worker',home,db,key],cwd=TEMP,stdout=stream,stderr=stream,
                               input=token.encode(),check=True)
    return immutable(end,dict(registration=reg,candidate=ref(ZIP),started=start,ended=stamp(),before=before,after=inventory(store),
        raw=[ref(AREA/p) for p in ('cold-1.json','cold-2.json','fixture/registry.sqlite')]))


if __name__=='__main__':
    if sys.argv[1:2]==['worker']:child(Path(sys.argv[2]).resolve(),Path(sys.argv[3]).resolve(),sys.argv[4])
    else:print(run())
