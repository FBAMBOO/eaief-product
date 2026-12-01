"""Isolated renderer binding and a receipt-backed, exact-byte local receiver for 041."""
from contextlib import closing, contextmanager, ExitStack
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_capability_gate_037 import bind_host
from verify_system_policy_seal import wire,now
from verify_system_reuse import OUT,checked,read

BASE=OUT.parent/'remediation-041'
NATIVE=BASE/'native'
ORDER=OUT.parent/'remediation-040/order-capability'
ZIP=OUT.parent/'release-036/candidate/EAIEF-REF.zip'
INDEX='5096170135cae661f581c5e9e7c10009b48cdc4573f757b935ee84044c82fc82'
PROJECTION='e7edef9f6a63995ac13adc481d751cb013ab86c431ad4582b9435dae79c28ddc'


def module(name,sha):
    path=Path(__file__).with_name(name+'.py'); b=path.read_bytes();assert sha256(b).hexdigest()==sha
    ns={'__name__':name,'__file__':str(path)};exec(compile(b,str(path),'exec'),ns);return ns


def bindings(home,version):
    sys.path[:0]=[str(home/'src'),str(home/'tests/context')]
    from eaief.context import choices
    assert Path(choices.__file__).resolve()==home/'src/eaief/context/choices.py'
    if version=='041':module('line_index_projection_041',PROJECTION)['install'](choices,module('line_index_041',INDEX)['index_records'])


def seed_anchors():
    old=read(ORDER/'gate/end.json'); dest=NATIVE/'original-prior.sqlite';NATIVE.mkdir(parents=True,exist_ok=True)
    if dest.exists():return dest
    with closing(sqlite3.connect(dest)) as cache,cache:
        cache.execute('CREATE TABLE prior(mode,h,body BLOB,response BLOB,source,force INTEGER,PRIMARY KEY(mode,h))')
        for mode,bundle in old['regimes'].items():
            for f in bundle['rows']:
                with closing(sqlite3.connect(checked(f).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
                    for task,arm,seed,raw,d in db.execute('select task,variant,seed,raw,sha256 from cells'):
                        assert sha256(raw).hexdigest()==d; row=json.loads(raw);body=wire(row['receipt']['body']);h=sha256(body).hexdigest()
                        assert h==row['receipt']['sha256']==row['delivery']['body_sha256']
                        response=wire(row['delivery']['response']);force=int((task,seed) in [('T-AC-03',44),('T03',42)])
                        cache.execute('insert into prior values(?,?,?,?,?,?)',(mode,h,body,response,d,force))
        assert cache.execute('select count(*),sum(force) from prior').fetchone()==(288,8)
    return dest


def bind_receiver(home,track,version,lane,mode=None):
    folder=NATIVE/track;folder.mkdir(exist_ok=True);bindings(home,version)
    model=bind_host(home,folder);real_server=model.server
    name=track+'-'+version+'-'+(mode+'-' if mode else '')+str(lane)
    audit_db=folder/(name+'.sqlite')
    @contextmanager
    def server(self,profile=None):
        with ExitStack() as stack:
            db=stack.enter_context(closing(sqlite3.connect(audit_db)));db.execute('CREATE TABLE IF NOT EXISTS calls(seq INTEGER PRIMARY KEY, h,body BLOB,response BLOB,origin,source,started,finished)')
            cache=None
            if track=='original':
                cache=stack.enter_context(closing(sqlite3.connect((NATIVE/'original-prior.sqlite').as_uri()+'?mode=ro&immutable=1',uri=True)))
            elif version=='041':
                cache=stack.enter_context(closing(sqlite3.connect((NATIVE/'blind-prior.sqlite').as_uri()+'?mode=ro&immutable=1',uri=True)))
            infer=None
            def serve(payload):
                nonlocal infer
                assert type(payload) is bytes;h=sha256(payload).hexdigest();begin=now();source=None
                old=cache.execute('SELECT body,response,source,force FROM prior WHERE mode=? AND h=?',(mode or 'blind',h)).fetchone() if cache else None
                if old:assert old[0]==payload
                if old and not old[3]:
                    response=json.loads(old[1]);origin='existing_exact';source=old[2]
                else:
                    if infer is None:infer=stack.enter_context(real_server(self,profile='choice-1024-2'))
                    response=infer(payload);origin='fresh_native'
                    if old:source=old[2];assert response['prompt']==json.loads(old[1])['prompt']
                with db:db.execute('insert into calls(h,body,response,origin,source,started,finished) values(?,?,?,?,?,?,?)',
                                  (h,payload,wire(response),origin,source,begin,now()))
                return response
            yield serve
    model.server=server


def blind_cache(native_end):
    dest=NATIVE/'blind-prior.sqlite'
    if dest.exists():return dest
    receipt=read(checked(native_end)); bundle=read(checked(receipt['versions']['036']))
    with closing(sqlite3.connect(dest)) as cache,cache:
        cache.execute('CREATE TABLE prior(mode,h,body BLOB,response BLOB,source,force INTEGER,PRIMARY KEY(mode,h))')
        for f in bundle['raw']:
            with closing(sqlite3.connect(checked(f).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
                for raw,d in db.execute('SELECT raw,sha256 FROM cells'):
                    assert sha256(raw).hexdigest()==d;r=json.loads(raw);body=wire(r['receipt']['body']);h=sha256(body).hexdigest()
                    assert h==r['delivery']['body_sha256'];response=wire(r['delivery']['response']);prior=cache.execute('select body,response from prior where h=?',(h,)).fetchone()
                    if prior:
                        old=json.loads(prior[1]);assert prior[0]==body and old['content']==r['delivery']['response']['content']
                    else:cache.execute('insert into prior values(?,?,?,?,?,?)',('blind',h,body,response,d,0))
    return dest
