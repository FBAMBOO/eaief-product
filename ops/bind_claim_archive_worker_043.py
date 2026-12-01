"""Expose only the exact frozen JSON serializer in the receiver's Python environment."""
import ast
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from types import ModuleType,SimpleNamespace

SELF=Path(__file__).resolve();OPS=SELF.parent
sys.path.insert(0,str(OPS))
from run_claim_delivery_transfer_042 import engine
from verify_system_reuse import OUT,read,ref
from verify_system_root_causes_025 import immutable

TARGETS={
    '043':('run_claim_lifecycle_transfer_043.py','8f128423bed71113f88162775f84439ed7211701e8b94bfb47c02537d79c1f1b'),
    '044':('run_claim_format_transfer_044.py','12475ede3b6da052f137243c1c4d326bfad720287f3d182104a7e73ffc111666'),
    'preflight044':('preflight_claim_format_transfer_044.py','8502bb65699ec2fb38a318e6128481c01f71e8b3eb9894b7d42644c75612fc4d'),
}
SERIALIZER=OPS/'verify_system_policy_seal.py'
FRAGMENT='9a1199ff74b58b11fa84cf1586ab837328f017b1ec85a78884b3e4c80e49fbf0'
AREA=OUT.parent/'remediation-043/claim-lifecycle/transfer-replay-001'


def narrow_module():
    assert sha256(SERIALIZER.read_bytes()).hexdigest()=='138679791469b824bca864872b4062a6cd73717b82f3bacc51b28f68e7cb812d'
    text=SERIALIZER.read_text(encoding='utf8')
    node,=[q for q in ast.parse(text).body if isinstance(q,ast.FunctionDef) and q.name=='wire']
    source=ast.get_source_segment(text,node)
    assert sha256(source.encode()).hexdigest()==FRAGMENT
    module=ModuleType('verify_system_policy_seal');module.__file__=str(SERIALIZER);module.json=json
    exec(compile(source,str(SERIALIZER),'exec'),module.__dict__)
    return module


def load(name):
    file,digest=TARGETS[name];path=OPS/file
    assert sha256(path.read_bytes()).hexdigest()==digest
    spec=importlib.util.spec_from_file_location('archive_worker_'+name,path);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    return mod,path


def child(name,args):
    assert importlib.util.find_spec('win32crypt') is None
    if name=='044':os.environ['EAIEF_NATIVE_HOST_PROFILE']='choice-1024-2'
    sys.modules['verify_system_policy_seal']=narrow_module()
    mod,_=load(name)
    if args==['smoke']:
        payload={'Word':['quoted"','\n',2],'a':True};assert sys.modules['verify_system_policy_seal'].wire(payload)==json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
        return 'import-ok'
    assert args[0]=='worker';home=Path(args[1]).resolve()
    if name=='preflight044':return mod.worker(home)
    return mod.worker(home,int(args[2]))


def register():
    from verify_system_policy_seal import wire
    narrowed=narrow_module()
    examples=[{},[0,True,None,'Paragraph\n'],{'z':"It's a big deal.",'a':'"','x':{'b':'c'}}]
    assert all(narrowed.wire(x)==wire(x) for x in examples)
    for name in TARGETS:
        proc=subprocess.run([engine.SERVICE,'-I','-B','-X','utf8',SELF,'child',name,'smoke'],capture_output=True,check=True)
        assert b'import-ok' in proc.stdout
    p=AREA/'receiver-import-binding.json'
    return immutable(p,dict(program=ref(SELF),source=ref(SERIALIZER),function_sha256=FRAGMENT,targets={k:ref(OPS/n) for k,(n,_) in TARGETS.items()},
        pure_serializer_equivalent=len(examples),isolated_cold_imports=3,model_generations=0,
        reason='The evaluator owns DPAPI, whereas the isolated service deliberately lacks win32crypt. Bind only wire(value), the pinned two-line canonical JSON encoder used to store observations. Route only the target program child command through this loader. Source schema, authorized grants, product modules, answers, thresholds and model host stay those of the registered archives.'))


def run(name):
    r=read(AREA/'receiver-import-binding.json');assert r['program']==ref(SELF);mod,path=load(name)
    def dispatch(argv,**opts):
        index=next(i for i,arg in enumerate(argv) if isinstance(arg,Path) and arg.resolve()==path)
        assert argv[0]==engine.SERVICE and argv[index+1]=='worker'
        return subprocess.run([*argv[:index],SELF,'child',name,*argv[index+1:]],**opts)
    mod.subprocess=SimpleNamespace(run=dispatch)
    # The 044 controller also queries the live OS slot. Keep that non-worker safety check intact.
    if name=='044':
        def route(argv,**opts):
            return subprocess.run(argv,**opts) if argv[0]=='tasklist.exe' else dispatch(argv,**opts)
        mod.subprocess=SimpleNamespace(run=route)
    return mod.run()


if __name__=='__main__':
    if sys.argv[1:2]==['child']:print(child(sys.argv[2],sys.argv[3:]))
    elif sys.argv[1:]==['register']:print(register())
    else:print(run(sys.argv[1]))
