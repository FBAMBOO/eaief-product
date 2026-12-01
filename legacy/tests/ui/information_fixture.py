"""A synthetic M02/M03 authority with separate steward and verifier sessions."""
from contextlib import closing
from copy import deepcopy
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/registry"),str(ROOT/"tests/catalog")]
from eaief.catalog import Catalog
from eaief.registry import TypeRegistry,digest,references
from eaief.relations import Relations
from eaief.ui.view_3 import InformationExplorer
from fixture import allow,reference,session
from source_fixture import provision,publish,claim


def register_information(stack,inputs,pg,directory):
    from jsonschema import Draft202012Validator
    sys.path.insert(0,str(inputs/"F11/f1/p01"))
    from test_p01 import DEFS,TYPES,sample,checked
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    directory.mkdir(parents=True,exist_ok=False)
    clients,admin,observer,authority=stack.enter_context(provision(ROOT,inputs,pg,directory,mappings={"claim":"relation","resolved":"mapping"}))
    tenant="site_east"
    ids={"info-types":"steward","info-steward":"steward","info-verifier":"verifier"}
    tokens={k:secrets.token_urlsafe(32) for k in ids}
    reg,store,refs=clients[tenant]
    cats={n:Catalog(store,reg,v) for n,v in refs.items()}
    terms=("Net","USD","account-month","Finance")
    keys={}
    def put(src,entity,n,rev,known):
        fact=dict(zip(("name","unit","grain","domain"),terms),value=n,identity={"namespace":"ontology","id":"account"})
        row=claim(fact,rev,known,start=0,end=40,field="claim")
        key=publish(admin,tenant,src,entity,row)
        keys[src,entity,rev]=key
        return key
    put("file","statement",10,1,1)
    put("sql","comparison",12,1,12)
    state=directory/"relations.sqlite"
    def relations():return Relations({k:cats[k] for k in ("file","sql")},state,"none")
    with closing(relations()) as rel:
        for source,entity,rev in keys:rel.observe(source,entity,rev)
    kind="goal"
    contract=TYPES[kind]
    target="business-goal"
    schema_name=contract["payload_schema"].split("/")[-1]
    definition=DEFS[schema_name]
    schema_pin=digest(definition)
    Draft202012Validator.check_schema(definition)
    payload=sample(definition)
    example=json.loads((inputs/"F11/contracts/examples.v2.json").read_bytes())["InformationObject"]
    profile={k:deepcopy(example[k]) for k in ("source","authority_scope","temporal","access_policy_ref","sensitivity","owner","retention")}
    profile["source"]["source_id"]="offline-source"
    profile["authority_scope"]["scope"]["resource_ids"]=[target]
    with closing(sqlite3.connect(authority)) as db,db:
        db.execute("CREATE TABLE explorer_grants(actor TEXT PRIMARY KEY,role TEXT,enabled INTEGER,evidence INTEGER)")
        for a,role in ids.items():
            session(db,tokens[a],tenant,a,{"info-types":"schema_steward","info-steward":"steward","info-verifier":"verifier"}[a])
            db.execute("INSERT INTO explorer_grants VALUES(?,?,1,?)",(a,role,int(a=="info-verifier")))
            allow(db,tenant,a,"read",target)
        allow(db,tenant,"info-types","register_type",kind)
        allow(db,tenant,"info-steward","propose_information",target)
        for ref in references(payload):
            ref["tenant"]=tenant
            reference(db,tenant,ref["kind"],ref["id"],ref["revision"],ids,**{k:v for k,v in ref.items() if k not in {"tenant","kind","id","revision"}})
        checked(schema_name,payload)
        spec=reference(db,tenant,"artifact","goal-schema",1,ids,digest=schema_pin)
        test=reference(db,tenant,"validation","schema-example-check",1,ids,status="pass",subject_digest=schema_pin,producer_ref=tenant+":M09")
        source=reference(db,tenant,"source","offline-source",1,ids,information_profile=profile)
        proof=reference(db,tenant,"evidence","goal-proof",1,ids)
    obj=sample(DEFS["TypeRegistration"])
    obj.update(id="type:"+kind,type_id=kind,schema_version="2.0",tenant=tenant,taxonomy_tags=[contract["taxonomy"]],
               owner_ref="info-types",producer_ref=tenant+":M02",schema_digest=schema_pin,payload_schema_ref=spec,test_refs=[test],approved_revision=None)
    obj["authority_scope"]["scope"]["environment"]="SIM"
    proposal={"type":kind,"type_version":"2.0","content":payload,"source_ref":source,"evidence_refs":[proof]}
    item=dict(id="net-reconciliation",at=(8,30),terms=terms,relations=relations)
    def resolve(p):
        with closing(sqlite3.connect(authority)) as db:
            grant=db.execute("SELECT role,evidence FROM explorer_grants WHERE actor=? AND enabled=1",(p["actor"],)).fetchone()
        if p["tenant"]!=tenant or not grant or p["role"]!=grant[0]:raise PermissionError("No current information delegation")
        ops={"info-types":("register_type","mapping","version_diff"),"info-steward":("propose","mapping","version_diff"),
             "info-verifier":("mapping","version_diff","evidence","resolve_conflict")}[p["actor"]]
        native=TypeRegistry(inputs/"F11/contracts",authority,tokens[p["actor"]])
        return dict(registry=native,types={kind:obj},proposals={target:proposal},relations={item["id"]:item},evidence=bool(grant[1]),operations=ops)
    decisions=directory/"adjudications.sqlite"
    return InformationExplorer(resolve,decisions),ids,dict(authority=authority,observer=observer,admin=admin,decisions=decisions,keys=keys,relations=relations)
