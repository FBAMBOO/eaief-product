"""Conditionally run the precommitted 042 study through the installed 036 reference receiver."""
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_identity_transfer_040 import engine
from system_capability_gate_037 import bind_host
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/'remediation-042/transfer';PANEL=BASE/'panel';SELF=Path(__file__).resolve()


def protocol():
    plan=ref(PANEL/'commitment.json');c=read(checked(plan));old=read(OUT.parent/'remediation-040/identity-transfer/blind-native-036/registration.json');p=BASE/'protocol.json'
    return immutable(p,dict(registered=read(p)['registered'] if p.exists() else engine.now(),commitment=plan,candidate=c['candidate'],
        package=c['anchor_package'],descriptor=c['descriptor'],original_worker=old['worker'],runner=ref(SELF),scorer=ref(SELF.with_name('verify_atomic_transfer_042.py')),
        gate=(BASE.parent/'review.json').relative_to(OUT.parents[3]).as_posix(),
        design='Only upon eligible_for_fresh_blind=true. Run 036 and 042 in series; all 288 native rows per subject, ordinary ContextService, two arms, both original budgets, three complete option orders, one receiver. No historical answers or cross-subject reuse. independently reconstruct the source reading, per-family opposite transfer and paired threshold before reporting an outcome.'))


def decision():
    reg=protocol();r=read(checked(reg));p=BASE.parent/'review.json'
    if not p.exists():return None
    outcome=read(p);assert type(outcome['eligible_for_fresh_blind']) is bool
    return immutable(BASE/'admission.json',dict(protocol=reg,independent_development=ref(p),eligible=outcome['eligible_for_fresh_blind'],
        fresh_execution='authorized' if outcome['eligible_for_fresh_blind'] else 'locked after independent development screen',commitment=r['commitment']))


def run(version):
    admission=decision();assert admission and read(checked(admission))['eligible'];plan=read(checked(protocol()));commit=read(checked(plan['commitment']))
    folder=BASE/('blind-native-'+version);out=folder/version;out.mkdir(parents=True,exist_ok=True)
    if (folder/'end.json').exists():return ref(folder/'end.json')
    if version=='042':checked(ref(BASE/'blind-native-036/end.json'))
    public=checked(commit['public']);source=folder/'records.sqlite';rows={q['id']:q['record'] for q in read(public)}
    with closing(sqlite3.connect(source)) as db,db:
        db.execute('CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY,body TEXT NOT NULL)')
        if not db.execute('select 1 from records limit 1').fetchone():db.executemany('insert into records values(?,?)',rows.items())
        assert dict(db.execute('select id,body from records'))==rows and len(rows)==24
    p=folder/'registration.json';d=read(checked(plan['descriptor']))
    reg=immutable(p,dict(registered_at=read(p)['registered_at'] if p.exists() else engine.now(),track='atomic-transfer-042',protocol=protocol(),admission=admission,
        public=commit['public'],source=ref(source),commitment=plan['commitment'],candidates={version:plan['package']},weights=commit['model_sha256'],worker=plan['original_worker'],
        runner=ref(SELF),worker_origin=plan['original_worker'],descriptor=plan['descriptor'],impact=plan['descriptor'],supply=d['source'],model_adapter=d['adapter']))
    sp=out/'start.json';immutable(sp,dict(registration=reg,started=read(sp)['started'] if sp.exists() else engine.now()))
    with TemporaryDirectory(prefix='eaief-atomic-042-transfer-',ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();engine.candidate_env.CANDIDATE=checked(plan['package']);engine.candidate_env.stage(home,'trial')
        shutil.copyfile(public,home/'public.json');shutil.copyfile(source,home/'records.sqlite')
        for i in range(3):
            with (out/f'lane-{i}.log').open('ab') as log:
                subprocess.run([engine.SERVICE,'-I','-B','-X','utf8',SELF,'worker',version,home,str(i)],cwd=engine.TEMP,stdout=log,stderr=log,check=True)
    files=sorted(out.glob('lane-*.sqlite'));assert len(files)==3
    for f in files:
        with closing(sqlite3.connect(f.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:assert db.execute('select count(*) from cells').fetchone()==(96,)
    receipt=immutable(out/'end.json',dict(registration=reg,candidate=plan['package'],started=read(sp)['started'],ended=engine.now(),raw=[ref(f) for f in files]))
    return immutable(folder/'end.json',dict(registration=reg,versions={version:receipt},sealed_at=engine.now()))


if __name__=='__main__':
    os.environ['EAIEF_NATIVE_HOST_PROFILE']='choice-1024-2'
    if sys.argv[1:2]==['worker']:
        ver,home,lane=sys.argv[2],Path(sys.argv[3]).resolve(),int(sys.argv[4]);assert ver in ('036','042');folder=BASE/('blind-native-'+ver)
        plan=read(checked(read(folder/'registration.json')['protocol']));bind_host(home,folder/ver);sys.path.insert(0,str(home/'src'))
        if ver=='042':
            import eaief.context.choices as choices
            source=checked(plan['candidate']);ns={'__name__':'isolated_atomic_projection','__file__':str(source)};exec(compile(source.read_bytes(),str(source),'exec'),ns);ns['install'](choices)
        w=checked(plan['original_worker']);scope={**vars(engine),'RUN':folder,'PANEL':PANEL}
        def protect(event,args):
            if event=='open' and isinstance(args[0],str) and 'independent-oracles' in Path(args[0]).parts:raise PermissionError('Oracle outside receiver')
        sys.addaudithook(protect);exec(compile(w.read_bytes(),str(w),'exec'),scope);scope['worker'](home,ver,lane)
    elif sys.argv[1:]==['register']:print(protocol())
    elif sys.argv[1:]==['decision']:print(decision())
    elif sys.argv[1:] in (['036'],['042']):print(run(sys.argv[1]))
