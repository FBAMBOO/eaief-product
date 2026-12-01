"""Check native derivation roots, authority withdrawal, counterevidence and scoped certificates."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory,gettempdir


def run(home,out,helper):
    sys.path[:0]=[str(home/"src"),str(home/"tests/catalog"),str(home/"tests/context")]
    from eaief.catalog import Catalog
    from eaief.relations import Relations
    from source_fixture import provision,claim,publish
    pg=Path(gettempdir()).resolve()/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    inputs=home/".runtime/verified"
    with TemporaryDirectory(dir=home) as tmp,provision(home,inputs,pg,Path(tmp),mappings={"x":"relation"}) as (clients,admin,observer,_):
        reg,store,refs=clients["site_east"]
        cat={k:Catalog(store,reg,refs[k]) for k in ("file","sql","api")}
        service=Relations(cat,Path(tmp)/"relations.sqlite","none")
        terms=dict(name="hours",unit="hours",grain="team",domain="operations",value=11,identity={"namespace":"office","id":"A"})
        def add(source,ref=None):
            data=dict(terms)
            if ref:data["origin"]=ref
            row=claim(data,1,1,end=12,field="x")
            pin=publish(admin,"site_east",source,"team",row)
            service.observe(source,"team",1)
            return dict(source=source,entity="team",sha256=pin)
        try:
            first=add("file");second=add("sql",first);third=add("api",second)
            def calculate():return service.evaluate("hours","hours","hours","team","operations",3,5)
            observed=calculate()
            rows=observer.execute("select source_key,source_digest,body,attested,authorized from eaief_catalog.source_evidence where entity_id='team' order by source_key").fetchall()
            admin.execute("update eaief_catalog.source_evidence set authorized=false where source_key='file' and entity_id='team'")
            withdrawn=calculate()
            assert observed["roots"]==[first["sha256"]] and withdrawn["roots"]==[] and not withdrawn["published"]
        finally:
            service.close()
    dst=home/"tests/reasoning/matched_certificate.py"
    dst.parent.mkdir(exist_ok=True,parents=True)
    if not dst.exists():shutil.copyfile(helper,dst)
    assert dst.read_bytes()==helper.read_bytes()
    sys.path.insert(0,str(dst.parent))
    from matched_certificate import native,fixture,authority,root_hash,Reasoner,ContextService,TABLES
    with TemporaryDirectory(dir=home) as tmp:
        folder=Path(tmp)
        src=folder/"facts.sqlite"
        source=native(inputs,src);roots={k:root_hash(v) for k,v in source.items()}
        counter="sha256:"+sha256(b"counterexample").hexdigest()
        cases=[fixture("baseline",roots),fixture("counter",{**roots,"counterevidence":counter},required=list(TABLES))]
        with authority(inputs,pg,folder,cases) as owner:
            contexts=ContextService(owner["catalog"],owner["gate"],folder/"contexts.sqlite",lambda x:[1],owner["resolve_credential"])
            port=Reasoner(contexts,inputs,src,folder/"certificates.sqlite")
            params=dict(m1="2026-10",m2="2026-11",cutoff=20)
            certs={c["case"]:port.issue(contexts.prepare(c["case"],c["question"],"full"),params) for c in cases}
            assert certs["baseline"]["certificate"]["outcome"]=="supported" and certs["counter"]["reason"]=="counterevidence_or_gap"
            owner["grant"]("baseline",2,{"allow":False})
            try:port.reopen(certs["baseline"]["reference"])
            except (PermissionError,ValueError) as err:denied=str(err)
            else:raise AssertionError("Withdrawn original still available")
            assert not owner["receiver"]
        result=dict(original=first,copy=second,retelling=third,source_records=rows,before=observed,withdrawn=withdrawn,
                    source_tables=source,roots=roots,certificates=certs,reopened_after_withdrawal=denied)
        (out/"native.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),"utf8")

if __name__=="__main__":
    run(*map(Path,sys.argv[1:]))
