import argparse
import copy
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import platform
from random import Random
import sqlite3
import sys
import tempfile
from threading import Thread
import unittest
from urllib.request import Request, urlopen
from wsgiref.simple_server import make_server, WSGIRequestHandler
from importlib.metadata import version

from records import Registry, instant, selectable
from server import COMMANDS, DEFS, EVENTS, PRODUCERS, ROOT, TYPES, WIRE, Deny, Service, checked, digest, document, ref_key, validator, walk_refs
from jsonschema import Draft202012Validator, FormatChecker

OUT = None
TRACE = []
EX = document("contracts/examples.v2.json")
SEED = 112501
NOW = "2026-11-25T00:00:00Z"
HASH = "sha256:" + "0"*64
def sample(schema):
    """Deterministic legal JSON witnesses; conditional special cases have explicit fixtures below."""
    if "$ref" in schema:
        value = sample(DEFS[schema["$ref"].split("/")[-1]])
        if "properties" in schema:
            value.update({k:sample(v) for k,v in schema["properties"].items()})
        return value
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return schema["enum"][0]
    if "anyOf" in schema:
        return sample(schema["anyOf"][0])
    if "oneOf" in schema and "properties" not in schema:
        return sample(schema["oneOf"][0])
    typ = schema.get("type")
    if isinstance(typ,list):
        typ = typ[0]
    if typ == "object":
        return {k:sample(schema["properties"][k]) for k in schema.get("required",[])}
    if typ == "array":
        return [sample(schema["items"]) for _ in range(schema.get("minItems",0))]
    if typ in ("integer","number"):
        return schema.get("minimum",1)
    if typ == "boolean":
        return True
    if typ == "string":
        if schema.get("format") == "date-time":
            return NOW
        if "sha256:" in schema.get("pattern",""):
            return HASH
        return "sim"
    return None

def fixture(name):
    body = sample(DEFS["Cmd_" + name])
    if name == "propose_plan":
        body["proposal"] = {"kind":"query", "query":sample(DEFS["QueryPlan"])}
        body["proposal"]["query"]["task_id"] = "local"
    if name == "propose_information":
        body.update(type="metric",type_version="2.0",content=copy.deepcopy(EX["InformationObject"]["content"]))
    if name == "request_execution":
        body["plan_ref"]["id"] = "local"
    return body

class ContractTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name,"sim.sqlite")
        roles = {r for row in COMMANDS.values() for r in row["eligible_roles"]} | {"guest"}
        sessions = {}
        grants = set()
        refs = {}
        targets = set()
        scope_grants = {}
        for tenant in ("sim","second"):
            for role in sorted(roles):
                principal = role+"-user"
                sessions[tenant+":"+role] = (tenant, principal, role)
                grants.add(("read_operation", tenant,principal))
                scope_grants[(tenant,principal)] = {digest(EX["Cmd_create_task"]["scope"]), digest(sample(DEFS["Scope"]))}
                for name,row in COMMANDS.items():
                    target = "local" if "{id}" in row["path"] else None
                    grants.add((tenant,principal,name,target))  # role and resource grant are independent conditions
                    for r in walk_refs(fixture(name)):
                        key = (tenant, *ref_key(r)[1:])
                        refs.setdefault(key,set()).add(principal)
                    if target:
                        targets.add((tenant,row["path"].split("/")[1],target,1,"requester-user",HASH))
        self.app = Service(self.path,sessions,grants,refs,targets,scope_grants)

    def call(self,name,role=None,body=None,key="key",etag="current",tenant="sim",raw=None,wire=WIRE,
             method="POST",path=None,expected=None,label=None):
        rule = COMMANDS[name]
        role = role or rule["eligible_roles"][0]
        path = path or "/v2"+rule["path"].replace("{id}","local")
        if body is None:
            body = fixture(name)
        if etag == "current":
            if "{id}" in rule["path"]:
                with closing(sqlite3.connect(self.path)) as db:
                    n = db.execute("SELECT rev FROM target WHERE tenant=? AND kind=? AND id='local'",
                                   (tenant,rule["path"].split("/")[1])).fetchone()[0]
                etag = f'"{n}"'
            else:
                etag = None
        raw = raw if raw is not None else json.dumps(body).encode()
        environ={"REQUEST_METHOD":method,"PATH_INFO":path,"HTTP_AUTHORIZATION":"Bearer "+tenant+":"+role,
                 "HTTP_EAIEF_CONTRACT":wire,"HTTP_IDEMPOTENCY_KEY":key,"CONTENT_LENGTH":str(len(raw)),
                 "wsgi.input":BytesIO(raw)}
        if etag is not None:
            environ["HTTP_IF_MATCH"] = etag
        status = []
        payload = json.loads(b"".join(self.app.wsgi(environ,lambda s,h:status.append(s))))
        code = int(status[0][:3])
        checked("Operation" if code == 202 else "Problem",payload) if code != 200 else None
        if label is not None:
            TRACE.append(dict(case=label,method=method,path=path,role=role,tenant=tenant,key=key,
                              etag=etag,wire=wire,request=raw.decode(),response_code=code,response=payload))
        if expected is not None:
            self.assertEqual(code,expected,(name,role,payload))
        return code,payload

    def test_01_lint_contracts_and_examples(self):
        api = document("contracts/openapi.v2.json")
        schema = document("contracts/eaief.v2.schema.json")
        Draft202012Validator.check_schema(schema)
        self.assertEqual(DEFS,json.loads(json.dumps(api["components"]["schemas"]).replace("#/components/schemas/","#/$defs/")))
        def inspect(node,doc):
            if isinstance(node,list):
                for x in node:inspect(x,doc)
            if isinstance(node,dict):
                if "$ref" in node:
                    r=node["$ref"];self.assertTrue(r.startswith("#/"),r);out=doc
                    for part in r[2:].split("/"):out=out[part.replace("~1","/").replace("~0","~")]
                for x in node.values():inspect(x,doc)
        for doc in (api,schema,document("input_v1/contracts/openapi.json"),document("input_v1/contracts/eaief.schema.json")):
            inspect(doc,doc)
        for n,x in EX.items():checked(n,x)
        original = document("input_v1/contracts/eaief.schema.json")
        for n,x in document("input_v1/contracts/examples.json").items():
            Draft202012Validator({"$defs":original["$defs"],"$ref":"#/$defs/"+n},format_checker=FormatChecker()).validate(x)
        for key,reg in TYPES.items():
            name = reg["payload_schema"].split("/")[-1]
            checked(name,sample(DEFS[name]))
        state=document("contracts/state_machines.json")
        for model,machine in (("TaskState","task"),("Execution","execution"),("Knowledge","knowledge")):
            nodes=set(state[machine]["transitions"])
            self.assertEqual(nodes,set(DEFS[model]["properties"]["state"]["enum"]))
            self.assertIn(state[machine]["initial"],nodes)
            for successors in state[machine]["transitions"].values():self.assertTrue(set(successors)<=nodes)
        for name,row in COMMANDS.items():
            op=api["paths"][row["path"]]["post"]
            self.assertEqual((name,row["permission"],row["eligible_roles"]),(op["operationId"],op["x-required-permission"],op["x-eligible-roles"]))
            self.assertEqual([x for x in op["responses"] if x.startswith("2")],["202"])
            checked("Cmd_"+name,fixture(name))
        print("LINT results",len(DEFS),"definitions",len(COMMANDS),"commands",len(TYPES),"information types",len(EVENTS),"events")

    def test_02_every_command_and_role(self):
        roles = sorted({r for c in COMMANDS.values() for r in c["eligible_roles"]} | {"guest"})
        for name,row in COMMANDS.items():
            for role in roles:
                self.call(name,role,key=name+role,expected=202 if role in row["eligible_roles"] else 403,label="role_matrix")

    def test_03_concurrent_replays_and_CAS(self):
        name="cancel_task"
        with ThreadPoolExecutor(10) as pool:
            same=list(pool.map(lambda _:self.call(name,etag='"1"',label="same_key"),range(24)))
        self.assertEqual({x[0] for x in same},{202})
        self.assertEqual(len({x[1]["operation_id"] for x in same}),1)
        self.call(name,body={"reason":"other"},etag='"1"',expected=409,label="different_body")
        self.call(name,etag='"2"',expected=409,label="different_etag_same_key")
        self.call(name,etag='"1"',key="fresh",expected=412,label="stale")
        self.call(name,key="fresh",etag=None,expected=428,label="missing")
        self.call(name,key="fresh",etag='W/"2"',expected=412,label="weak")
        with ThreadPoolExecutor(8) as pool:
            competing=list(pool.map(lambda i:self.call(name,key="k"+str(i),etag='"2"',label="distinct_concurrent_keys"),range(12)))
        self.assertEqual(sorted(x[0] for x in competing),[202]+[412]*11)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual((db.execute("SELECT count(*) FROM operation").fetchone()[0],db.execute("SELECT count(*) FROM outbox").fetchone()[0]),(2,2))
        self.app.grants.remove(("sim","requester-user",name,"local"))
        self.call(name,etag='"1"',expected=403,label="replay_after_revocation")

    def test_04_seeded_mutations(self):
        rng = Random(SEED)
        names=list(COMMANDS)
        seen=set()
        for i in range(1000):
            name=rng.choice(names)
            case=i%5
            key="m"+str(i); nonce = f"{rng.getrandbits(64):016x}"
            body=fixture(name)
            if case==0:
                field=rng.choice(list(body));del body[field];body["unexpected_"+nonce]=None
            elif case==1:
                field=rng.choice(list(body));body[field]=[nonce,{}] if not isinstance(body[field],list) else {"invalid":nonce}
            elif case==2:
                name="decide_approval";body=fixture(name);body["binding_digest"]="sha256:"+nonce
            elif case==3:
                name="propose_information";body=fixture(name)
                body["source_ref"].update(tenant=rng.choice(["sim","second"]),id="unregistered-"+nonce)
            else:
                name="handoff_task";body=fixture(name);body["expires_at"]="invalid-time-"+nonce
            fingerprint = digest([name,body]);self.assertNotIn(fingerprint,seen);seen.add(fingerprint)
            self.call(name,body=body,key=key,expected=403 if case==3 else 422,label="seeded_mutation")

    def test_05_migration_scope_and_trusted_records(self):
        legacy=document("input_v1/contracts/examples.json")["InformationObject"]
        self.call("create_task",body=legacy,expected=422,label="legacy_record_v2")
        self.call("create_task",method="GET",path="/v1/compatibility",wire="1.0",expected=200,label="legacy_read")
        self.call("create_task",path="/v1/objects",wire="1.0",expected=403,label="legacy_write")
        self.call("create_task",wire="2.0.0-rc.1",expected=422,label="old_rc_write")
        for k in ("/approvals","/policy-decisions","/receipts","/validations","/knowledge","/sufficiency"):
            self.call("create_task",path="/v2"+k,expected=404,label="public_record_rejected")
        for field in ("tenant","principal_ref","producer_ref","status","attestation_ref","approver_ref","policy_epoch"):
            self.call("decide_approval",body=fixture("decide_approval")|{field:"claimed"},expected=422,label="forged_"+field)
        self.call("create_task",raw=b'{"scope":1,"scope":2}',expected=400,label="duplicate_json")
        self.call("create_task",raw=b'{"n":1e9999}',expected=400,label="nonfinite")
        with self.assertRaises(Deny):self.app.import_legacy("sim:agent","sim","job",legacy)
        self.assertEqual(self.app.import_legacy("sim:M16","sim","job",legacy),self.app.import_legacy("sim:M16","sim","job",legacy))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("select count(*) from quarantine").fetchone()[0],1)
            self.assertEqual(db.execute("select count(*) from operation").fetchone()[0],0)
            db.execute("update target set requester='approver-user' where kind='approval-requests'");db.commit()
        self.call("decide_approval",expected=403,label="self_approval")
        name="propose_information"
        body=fixture(name);body["source_ref"]["kind"]="plan"
        self.call(name,body=body,expected=422,label="wrong_kind")
        body=fixture(name);body["type_version"]="legacy"
        self.call(name,body=body,expected=422,label="wrong_type_version")
        body=fixture(name);body["source_ref"]["tenant"]="second"
        self.call(name,body=body,expected=403,label="foreign_ref")
        body=fixture(name);self.app.refs[ref_key(body["source_ref"])].discard("connector-user")
        self.call(name,body=body,expected=403,label="same_tenant_reference_denied")

    def test_06_loopback_HTTP(self):
        class Quiet(WSGIRequestHandler):
            def log_message(self,*args):pass
        with make_server("127.0.0.1",0,self.app.wsgi,handler_class=Quiet) as host:
            t=Thread(target=host.serve_forever,daemon=True);t.start()
            try:
                base="http://127.0.0.1:"+str(host.server_port)
                headers={"Authorization":"Bearer sim:requester","EAIEF-Contract":WIRE,"Idempotency-Key":"http","Content-Type":"application/json"}
                with urlopen(Request(base+"/v2/tasks",data=json.dumps(EX["Cmd_create_task"]).encode(),headers=headers),timeout=5) as resp:
                    self.assertEqual(resp.status,202);location=resp.headers["Location"];op=json.load(resp)
                with urlopen(Request(base+location,headers=headers),timeout=5) as resp:
                    self.assertEqual(json.load(resp),op)
                TRACE.append(dict(case="loopback",request="POST /v2/tasks; GET returned Location",post=202,get=200,operation=op))
            finally:
                host.shutdown();t.join()

