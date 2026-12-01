"""Keep oracle-only dependencies outside the isolated inference interpreter."""
import ast
from datetime import datetime,timezone
import json
from pathlib import Path
import runpy
import subprocess
import sys
from types import ModuleType

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve();RUNNER=SELF.with_name('run_line_index_041.py');BASE=OUT.parent/'remediation-041'


def register():
    p=BASE/'native/worker-import-binding.json';plan=read(BASE/'native/protocol.json');assert checked(plan['runner'])==RUNNER
    if p.exists():
        prev=read(p);assert prev['bridge']==ref(SELF);return ref(p)
    assert not any((BASE/'native').glob('*/*.sqlite'))
    log=BASE/'original/fixed/worker-0.log';text=log.read_bytes();assert b'win32crypt' in text and b'ModuleNotFoundError' in text
    saved=BASE/'native/worker-import-failure.log';saved.write_bytes(text)
    return immutable(p,dict(registered_at=datetime.now(timezone.utc).isoformat(),protocol=ref(BASE/'native/protocol.json'),bridge=ref(SELF),
        shared_json_clock=ref(SELF.with_name('verify_system_policy_seal.py')),failure=ref(saved),initial_native_calls=0,
        change='The isolated service Python has no oracle DPAPI package. Load only the original wire and now AST function bodies, and inject two public panel directory constants into worker imports. All scoring, input, rendering, delivery and model code remains pinned; oracle key and plaintext are inaccessible to inference.'))


def isolated():
    reg=read(checked(register()));module=ModuleType('verify_system_policy_seal');module.__dict__.update(datetime=datetime,timezone=timezone,json=json)
    src=checked(reg['shared_json_clock']);funcs=[n for n in ast.parse(src.read_bytes()).body if isinstance(n,ast.FunctionDef) and n.name in ('wire','now')]
    assert len(funcs)==2;exec(compile(ast.Module(body=funcs,type_ignores=[]),str(src),'exec'),module.__dict__)
    sys.modules[module.__name__]=module
    panel=ModuleType('seal_line_index_transfer_041');panel.BASE,panel.PANEL=BASE,BASE/'blind/panel';sys.modules[panel.__name__]=panel


if __name__=='__main__':
    register()
    if sys.argv[1] in ('worker','blind-worker'):isolated()
    else:
        original=subprocess.run
        def launch(args,*xs,**opts):
            if isinstance(args,list) and len(args)>6 and Path(str(args[5]))==RUNNER and args[6] in ('worker','blind-worker'):
                args=[*args];args[5]=SELF
            return original(args,*xs,**opts)
        subprocess.run=launch
    runpy.run_path(str(RUNNER),run_name='__main__')
