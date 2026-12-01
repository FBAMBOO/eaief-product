"""Run the prospective projection on the old business gate and then a six-sector mixed-format panel."""
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import native_line_index_041 as receiver
import system_order_capability_gate_040 as gateway
from run_identity_transfer_040 import engine
from seal_line_index_transfer_041 import BASE,PANEL
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve();ORIGINAL=BASE/'original';BLIND=BASE/'blind'


def protocol():
    p=BASE/'native/protocol.json';old=read(receiver.ORDER/'gate/registration.json');worker=read(receiver.ORDER.parent/'identity-transfer/blind-native-036/registration.json')['worker']
    return immutable(p,dict(registered=read(p)['registered'] if p.exists() else engine.now(),candidate=ref(receiver.ZIP),
        package_profile=old['descriptor'],old_native=ref(receiver.ORDER/'gate/end.json'),old_review=ref(receiver.ORDER/'review/overall-gate.json'),
        commitment=ref(PANEL/'commitment.json'),worker=worker,original_runner=ref(Path(gateway.__file__).resolve()),
        source_runner=ref(Path(gateway.cap.gate.reference.__file__).resolve()),runner=ref(SELF),receiver=ref(Path(receiver.__file__).resolve()),
        index=ref(SELF.with_name('line_index_041.py')),projection=ref(SELF.with_name('line_index_projection_041.py')),
        reviewer=ref(SELF.with_name('verify_line_index_041.py')),old_compatible_requests=ref(receiver.seed_anchors()),
        qualification='Exploratory 041/7B projection on unmodified 036 release. Original 24-task gate and new six-family transfer; compare to 036 and no retrieval with paired 10000 bootstrap seed 9246 and original lower confidence boundary -5 percent independently in each budget. Neither test formally promotes this object.',
        replay='Original: all 288 logical rows travel through the installed ContextService; regenerate source SQL, verify request bytes, reuse only the same signed-weight/same-body native response. Freshly repeat both arms of T03/seed 42 and T-AC-03/seed 44 separately in each budget. Blind: all 288 ordinary anchor requests physically execute; projected arm independently recreates all 288 context requests and reuses an anchor response only if the full received bytes and model controls are identical. Source lookup, revocation and count verification remain per-key.',
        subject='Qwen2.5-7B-Instruct Q3_K_M; 8 CPU threads, a single loopback receiver, total 1024 tokens and max output 2, zero external cost. There are 72 paired keys per budget on each panel.'))


def original_register():
    design=protocol(); p=read(checked(design));old=read(receiver.ORDER/'gate/registration.json');public=read(checked(old['public_metadata']))
    for m in ('fixed','free'): (ORIGINAL/m).mkdir(parents=True,exist_ok=True)
    metadata=ORIGINAL/'public-task-metadata.json';gateway.cap.freeze(metadata,public)
    path=ORIGINAL/'registration.json'; registration=dict(old,registered_at=read(path)['registered_at'] if path.exists() else engine.now(),
        projection_protocol=design,driver=ref(SELF),public_metadata=ref(metadata),source_execution=p['source_runner'],
        previous_gate=p['old_native'],scope='PROSPECTIVE_DIAGNOSTIC_041',scorer=p['reviewer'])
    gateway.cap.freeze(path,registration);return path,public


def run_original():
    main=gateway.cap.gate;main.AREA,main.ZIP,main.SELF,main.register,main.ThreadPoolExecutor=ORIGINAL,receiver.ZIP,SELF,original_register,gateway.cap.one_lane
    main.run()


def register_blind(version):
    design=protocol();plan=read(checked(design));commit=read(checked(plan['commitment']));public=checked(commit['public']);folder=BLIND/('blind-native-'+version)
    folder.mkdir(exist_ok=True);source=folder/'records.sqlite';docs={q['id']:q['record'] for q in read(public)}
    with closing(sqlite3.connect(source)) as db,db:
        db.execute('CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY,body TEXT NOT NULL)')
        if not db.execute('select 1 from records limit 1').fetchone(): db.executemany('insert into records values(?,?)',docs.items())
        assert len(docs)==24 and dict(db.execute('select id,body from records'))==docs
    reg=folder/'registration.json';d=read(checked(plan['package_profile']));history=ref(ORIGINAL/'end.json')
    cache=ref(receiver.blind_cache(ref(BLIND/'blind-native-036/end.json'))) if version=='041' else None
    return immutable(reg,dict(registered_at=read(reg)['registered_at'] if reg.exists() else engine.now(),track='line-index-041',projection_protocol=design,
        public=commit['public'],source=ref(source),commitment=plan['commitment'],candidates={version:plan['candidate']},weights=commit['model_sha256'],
        worker=plan['worker'],runner=ref(SELF),worker_origin=plan['worker'],descriptor=plan['package_profile'],impact=plan['package_profile'],supply=d['source'],
        model_adapter=d['adapter'],predecessor=history,prior_exact_cache=cache))


def run_blind(version):
    reg=register_blind(version);r=read(checked(reg));folder=BLIND/('blind-native-'+version);out=folder/version;out.mkdir(exist_ok=True)
    if (folder/'end.json').exists():return ref(folder/'end.json')
    start=out/'start.json';immutable(start,dict(registration=reg,started=read(start)['started'] if start.exists() else engine.now()))
    with TemporaryDirectory(prefix='eaief-line-panel-041-',ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();engine.candidate_env.CANDIDATE=receiver.ZIP;engine.candidate_env.stage(home,'trial')
        shutil.copyfile(checked(r['public']),home/'public.json');shutil.copyfile(checked(r['source']),home/'records.sqlite')
        for i in range(3):
            with (out/f'lane-{i}.log').open('ab') as log:
                subprocess.run([engine.SERVICE,'-I','-B','-X','utf8',SELF,'blind-worker',version,home,str(i)],cwd=engine.TEMP,stdout=log,stderr=log,check=True)
    files=sorted(out.glob('lane-*.sqlite'));assert len(files)==3
    for p in files:
        with closing(sqlite3.connect(p.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:assert db.execute('select count(*) from cells').fetchone()==(96,)
    p=out/'end.json';bundle=immutable(p,dict(registration=reg,candidate=ref(receiver.ZIP),started=read(start)['started'],ended=engine.now(),raw=[ref(f) for f in files]))
    return immutable(folder/'end.json',dict(registration=reg,versions={version:bundle},sealed_at=engine.now()))


if __name__=='__main__':
    os.environ['EAIEF_NATIVE_HOST_PROFILE']='choice-1024-2'
    if sys.argv[1:2]==['worker']:
        mode,home,lane=sys.argv[2],Path(sys.argv[3]).resolve(),int(sys.argv[4]);receiver.bind_receiver(home,'original','041',lane,mode)
        runner=gateway.cap.gate.reference;runner.AREA,runner.ZIP=ORIGINAL,receiver.ZIP;runner.worker(mode,home,lane)
    elif sys.argv[1:2]==['blind-worker']:
        ver,home,lane=sys.argv[2],Path(sys.argv[3]).resolve(),int(sys.argv[4]);folder=BLIND/('blind-native-'+ver);r=read(folder/'registration.json')
        receiver.bind_receiver(home,'blind',ver,lane);code=checked(r['worker']);scope={**vars(engine),'RUN':folder,'PANEL':PANEL}
        def guard(event,args):
            if event=='open' and isinstance(args[0],str) and 'independent-oracles' in Path(args[0]).parts:raise PermissionError('Oracle outside receiver')
        sys.addaudithook(guard);exec(compile(code.read_bytes(),str(code),'exec'),scope);scope['worker'](home,ver,lane)
    elif sys.argv[1:]==['register']:print(protocol())
    elif sys.argv[1:]==['original']:run_original()
    elif sys.argv[1:]==['blind-036']:print(run_blind('036'))
    elif sys.argv[1:]==['blind-041']:print(run_blind('041'))
    else: raise SystemExit('register | original | blind-036 | blind-041')
