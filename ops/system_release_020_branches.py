"""Check native branch sharing and reversible source authority on the sealed recursive relation release."""
from pathlib import Path
import json
import os
import subprocess
import sys
from tempfile import gettempdir,TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,ref,read,save,now
from system_trace_release import paths,SERVICE

RELEASE,PKG=paths("020")
SELF=Path(__file__).resolve()
EDGES=[("file","origin",None),("sql","first","origin"),("api","second","first"),("sql","sibling","origin")]
STATES=[("whole",["origin","first","second","sibling"]),("middle-retired",["origin","sibling"]),
        ("middle-restored",["origin","first","second","sibling"]),("origin-retired",[]),
        ("origin-restored",["origin","first","second","sibling"])]

def worker(home,out):
    sys.path[:0]=[str(home/"src"),str(home/"tests/catalog")]
    from eaief.catalog import Catalog
    from eaief.relations import Relations
    from source_fixture import provision,claim,publish
    pg=Path(gettempdir()).resolve()/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    with TemporaryDirectory(dir=home) as tmp,provision(home,home/".runtime/verified",pg,Path(tmp),mappings={"fact":"relation"}) as (clients,admin,observer,_):
        reg,store,refs=clients["site_east"];cats={s:Catalog(store,reg,refs[s]) for s in ("file","sql","api")}
        rel=Relations(cats,Path(tmp)/"native.sqlite","none");submitted={}
        try:
            for src,name,parent in EDGES:
                fact=dict(name="hours",value=11,grain="team",unit="hours",domain="operations",aggregation_sql="SELECT SUM(hours) FROM work",identity={"namespace":"office","id":"A"})
                if parent:fact["origin"]=submitted[parent]
                pin=publish(admin,"site_east",src,name,claim(fact,1,1,end=12,field="fact"));rel.observe(src,name,1)
                submitted[name]=dict(source=src,entity=name,sha256=pin)
            runs=[]
            for label,expected in STATES:
                if label!="whole":
                    segment="first" if label.startswith("middle") else "origin";src=submitted[segment]["source"]
                    admin.execute("UPDATE eaief_catalog.source_evidence SET authorized=%s WHERE tenant=%s AND source_key=%s AND entity_id=%s",
                                  (label.endswith("restored"),"site_east",src,segment))
                native=observer.execute("SELECT source_key,entity_id,source_digest,authorized FROM eaief_catalog.source_evidence WHERE tenant='site_east' ORDER BY entity_id").fetchall()
                product=rel.evaluate("business","hours","hours","team","operations",3,5)
                expected_pins={submitted[n]["sha256"] for n in expected}
                good=(set([r["sha256"] for r in product["witnesses"]])==expected_pins and len(product["witnesses"])==len(expected) and
                    product["roots"]==([submitted["origin"]["sha256"]] if expected else []) and product["value"]==(11 if expected else None) and
                    product["status"]==("candidate" if expected else "no_evidence") and not product["published"])
                runs.append(dict(label=label,native=native,product=product,expected=expected,passed=good))
            save(out/"native.json",dict(rows=submitted,observations=runs))
            assert all(r["passed"] for r in runs)
        finally:rel.close()

def run(attempt):
    out=RELEASE/"derivation-branches"/attempt;out.mkdir(parents=True)
    fixture=ROOT/"tests/catalog/source_fixture.py"
    save(out/"protocol.json",dict(revision="CR-F2-005",candidate=ref(PKG),registered_at=now(),driver=ref(SELF),fixture=ref(fixture),
        input_edges=EDGES,expected_visible_by_stage=STATES,threshold="Every visible derivative has the exact persisted source digest; one independent root per family. Current authority removal and restoration immediately constrain availability.",isolation="Product public observe/evaluate with local synthetic PostgreSQL authorities."))
    begin=now();reg=ref(out/"protocol.json");save(out/"start.json",dict(registered=reg,candidate=ref(PKG),started_at=begin))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="graph020-",ignore_cleanup_errors=True) as temp:
        home=Path(temp).resolve();candidate_env.CANDIDATE=PKG;candidate_env.stage(home,"trial")
        dest=home/"tests/catalog/source_fixture.py";assert dest.read_bytes()==fixture.read_bytes()
        longtmp=str(Path(gettempdir()).resolve());env={**os.environ,"TMP":longtmp,"TEMP":longtmp}
        p=subprocess.run([SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,out],env=env,cwd=ROOT,capture_output=True,timeout=180)
        (out/"run.log").write_bytes(p.stdout+p.stderr)
    save(out/"execution.json",dict(candidate=ref(PKG),started_at=begin,ended_at=now(),registration=reg,exit=p.returncode,raw=[ref(k) for k in sorted(out.iterdir()) if k.is_file()]))
    assert p.returncode==0,p.returncode
if __name__=="__main__":
    if sys.argv[1]=="worker":worker(*map(Path,sys.argv[2:]))
    else:run(sys.argv[1])

