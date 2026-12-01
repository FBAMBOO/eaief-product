"""Exercise typed catalog bindings on the frozen distribution and audit the ordinary blind request surface."""
import ast
from contextlib import closing
from hashlib import sha256
import inspect
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_identity_transfer_040 import BASE as IDENTITY, engine
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=IDENTITY.parent/"identity-catalog-binding"
SELF=Path(__file__).resolve()
MEMBERS=("src/eaief/context/disposition.py","src/eaief/relations/__init__.py","src/eaief/catalog/__init__.py","src/eaief/catalog/_temporal.py","adapters/source/class_4/__init__.py","tests/catalog/source_fixture.py")
STATES=("same","reversed","distinct","other_mapping","unattested")


def register():
    packages={v:ref(OUT.parent/f"release-{v}/candidate/EAIEF-REF.zip") for v in ("035","036")}
    hashes={}
    for v,pin in packages.items():
        with ZipFile(checked(pin)) as z: hashes[v]={n:sha256(z.read(n)).hexdigest() for n in MEMBERS}
    assert hashes["035"]==hashes["036"]
    p=BASE/"protocol.json"
    return immutable(p,dict(registered_at=read(p)["registered_at"] if p.exists() else engine.now(),packages=packages,
        identical_members=hashes["036"],program=ref(SELF),identity_native=ref(IDENTITY/"blind-native-036/end.json"),
        prior_relation_acceptance=ref(OUT.parent/"review/affected-relations-020.json"),states=STATES,
        operation="Inspect the real relation service, catalog and public native-disposition helper. Read original blind request grants/source fields. Independently seed isolated source facts under original warehouse locator IDs for two independent sources, explicit authorized ontology maps with digest pins and canonical identities. Compare identical canonical, reversed observation order, distinct canonical, mapping for another endpoint and unattested mapping; independently read physical source and mapping rows. No model requests, product conversion of unknowns, or changes to the original blind or product."))


def worker(home):
    reg=read(BASE/"protocol.json");pg=engine.TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin";os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    for m,h in reg["identical_members"].items(): assert sha256((home/m).read_bytes()).hexdigest()==h
    sys.path[:0]=[str(home),str(home/"src"),str(home/"tests/catalog")]
    from eaief.catalog import Catalog
    from eaief.context import ContextService
    from eaief.context.disposition import NativeDispositions
    from eaief.relations import Relations
    from source_fixture import claim,provision,publish
    from adapters.source.class_4 import project
    def surface(fn): return dict(module=fn.__module__,method=fn.__qualname__,arguments=list(inspect.signature(fn).parameters),line=inspect.getsourcelines(fn)[1])
    surfaces=[surface(fn) for fn in (ContextService.prepare,ContextService.reopen,ContextService.deliver,ContextService.native_dispositions,NativeDispositions.relation,Relations.evaluate,Catalog.resolve,project)]
    source=ast.parse((home/MEMBERS[0]).read_text('utf8'));method=next(x for x in ast.walk(source) if isinstance(x,ast.FunctionDef) and x.name=='relation')
    keys=next(sorted(set(v.value for v in e.elts)) for e in ast.walk(method) if isinstance(e,ast.Set) and len(e.elts)==7)
    with TemporaryDirectory(prefix="eaief-identity-catalog-040-",ignore_cleanup_errors=True) as tmp:
        local=Path(tmp).resolve()
        with provision(home,home/".runtime/verified",pg,local,mappings={"fact":"relation","mapped":"mapping"}) as (clients,admin,observer,_):
            registry,store,refs=clients["site_east"]; ports={s:Catalog(store,registry,refs[s]) for s in ("file","sql","api")}
            scenarios=[]
            for state in STATES:
                group='same' if state=='reversed' else state
                terms=dict(name="Casing count "+group,unit="pieces",grain="bin",domain="Pipe inventory")
                points={"file":"left/IR-79/"+group,"sql":"right/MD-12/"+group}; mapped={};facts={}
                for src,entity in points.items():
                    fact=claim(dict(**terms,value=21,identity={"namespace":src,"id":entity},aggregation_sql="SUM(pieces)"),1,1,end=40,field="fact")
                    if state!='reversed': publish(admin,"site_east",src,entity,fact)
                    ports[src].capture(entity,1); current=ports[src].resolve(entity,"relation",8,20); facts[src]=current
                    actual_entity=entity+"/other" if src=="sql" and state=="other_mapping" else entity
                    occurrence="@mapping/"+json.dumps([src,actual_entity],separators=(",",":"))
                    other_id=actual_entity!=entity
                    if other_id:
                        other_fact=dict(fact,value=dict(fact['value'],identity={'namespace':src,'id':actual_entity}))
                        witness=publish(admin,"site_east",src,actual_entity,other_fact)
                        ports[src].capture(actual_entity,1)
                        assert ports[src].resolve(actual_entity,"relation",8,20)["evidence"]["sha256"]==witness
                    else: witness=current["evidence"]["sha256"]
                    canonical='warehouse/casing/approved-other' if src=='sql' and state=='distinct' else 'warehouse/casing/approved-771'
                    target=claim(dict(source_sha256=witness,canonical=canonical),1,1,end=40,field="mapped")
                    if state!='reversed':publish(admin,"site_east","api",occurrence,target,attested=not(src=='sql' and state=='unattested'))
                    ports['api'].capture(occurrence,1); mapped[src]=dict(requested=entity,actual=actual_entity,occurrence=occurrence,
                        observation=ports['api'].resolve(occurrence,'mapping',8,20))
                service=Relations({s:ports[s] for s in points},local/(state+".sqlite"),"mature",ports["api"])
                try:
                    order=list(reversed(points)) if state=='reversed' else list(points)
                    for src in order: service.observe(src,points[src],1)
                    result=service.evaluate(use=state,**terms,as_of=8,known_at=20)
                finally:service.close()
                scenarios.append(dict(state=state,terms=terms,order=order,entities=points,facts=facts,mappings=mapped,result=result))
            physical=[dict(source=s,entity=e,body=b,sha256=h,attested=a,authorized=z) for s,e,b,h,a,z in observer.execute(
                'SELECT source_key,entity_id,body,source_digest,attested,authorized FROM eaief_catalog.source_evidence ORDER BY source_key,entity_id')]
    return immutable(BASE/"native.json",dict(protocol=ref(BASE/"protocol.json"),api=surfaces,query_fields=keys,scenarios=scenarios,physical=physical,model_sends=0))


def run():
    spec=register(); p=read(checked(spec))
    if not (BASE/"native.json").exists():
        with TemporaryDirectory(prefix="eaief-identity-relation-040-",ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();engine.candidate_env.CANDIDATE=checked(p["packages"]["036"]);engine.candidate_env.stage(home,"trial")
            subprocess.run([engine.SERVICE,"-I","-B","-X","utf8",SELF,"worker",home],cwd=home,check=True)
    return ref(BASE/"native.json")


if __name__=="__main__": print(worker(Path(sys.argv[2]).resolve()) if sys.argv[1:2]==["worker"] else run())
