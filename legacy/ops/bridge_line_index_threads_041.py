"""Allow the serial local HTTP handler to use the receiver's receipt-only SQLite handles."""
from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parent))
import bridge_line_index_041 as isolated
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve();ROOT=isolated.BASE;NATIVE=ROOT/'native'


def register():
    p=NATIVE/'worker-thread-binding.json'
    if p.exists():
        r=read(p);assert checked(r['adapter'])==SELF;return ref(p)
    proof=isolated.register(); counts={}
    for f in (NATIVE/'original').glob('*.sqlite'):
        with closing(sqlite3.connect(f.as_uri()+'?mode=ro',uri=True)) as db:counts[f.name]=db.execute('select count(*) from calls').fetchone()[0]
    assert counts and not any(counts.values())
    text=(ROOT/'original/fixed/worker-0.log').read_bytes();assert b'SQLite objects created in a thread' in text
    log=NATIVE/'worker-thread-failure.log';log.write_bytes(text)
    return immutable(p,dict(registered_at=datetime.now(timezone.utc).isoformat(),previous=proof,adapter=ref(SELF),failure=ref(log),initial_calls=counts,
        change='The installed ContextService uses a separate local HTTP thread for each synchronous receipt. Permit these receiver-only SQLite connections to be read/appended by the sequential HTTP callback from the same single-slot process. All business scoring, packet validation, model and original public protocol are unchanged.'))


if __name__=='__main__':
    register()
    if sys.argv[1] in ('worker','blind-worker'):
        isolated.isolated();import native_line_index_041 as receiver
        def receipt_connection(path,*args,**kwargs):
            assert str(path).lower().replace('\\','/').find('/remediation-041/native/')>=0
            return sqlite3.connect(path,*args,check_same_thread=False,**kwargs)
        receiver.sqlite3=SimpleNamespace(connect=receipt_connection)
    else:
        original=subprocess.run
        def launch(args,*xs,**kw):
            if isinstance(args,list) and len(args)>6 and Path(str(args[5]))==isolated.RUNNER and args[6] in ('worker','blind-worker'):
                args=list(args);args[5]=SELF
            return original(args,*xs,**kw)
        subprocess.run=launch
    runpy.run_path(str(isolated.RUNNER),run_name='__main__')
