"""Independent SIM source roles, immutable oracle registration, test run and readback receipts."""
from contextlib import closing,contextmanager
from copy import deepcopy
import json
from pathlib import Path
import secrets
import sqlite3
import sys
from time import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import rfc8785

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/planning"),str(ROOT/"tests/registry")]
from capability_fixture import planning_fixture,pin
from eaief.registry import TypeRegistry
from fixture import reference,session


@contextmanager
def validation_fixture(inputs,pg,directory,*,planning=None):
    """Pass an existing W08 planning fixture as planning=(env,proposal), or provision the full signed local example."""
    from eaief.validation import Validator
    from contextlib import nullcontext
    directory=Path(directory)
    directory.mkdir(parents=True,exist_ok=True)
    with (planning_fixture(inputs,pg,directory/"planning") if planning is None else nullcontext(planning[0])) as env:
        proposal=env["planner"].propose(env["context_ref"],"query",env["params"]["query"]) if planning is None else planning[1]
        plan=proposal["plan"]
        tenant=proposal["reference"]["tenant"]
        token=secrets.token_urlsafe(24)
        registry_origin=directory/"reviewer.sqlite"
        from eaief.registry import initialize
        initialize(registry_origin)
        with closing(sqlite3.connect(registry_origin)) as db,db:
            session(db,token,tenant,"independent-qa","validator")
        reg=TypeRegistry(inputs/"F11/contracts",registry_origin,token)
        keys={k:Ed25519PrivateKey.generate() for k in ("artifact-writer","receipt-reader")}
        authority_db=directory/"validation-authority.sqlite"
        with closing(sqlite3.connect(authority_db)) as db,db:
            db.executescript((ROOT/"src/eaief/validation/specification.sql").read_text("utf8"))
        observation=directory/"observation"
        observation.mkdir()
        for side in ("artifact","readback"):
            with closing(sqlite3.connect(observation/(side+".sqlite"))) as db,db:
                db.executescript((ROOT/"src/eaief/validation/observation.sql").read_text("utf8"))
        now=[int(time())]
        port=Validator(reg,authority_db,observation,directory/"validations.sqlite",env["planner"].reopen,clock=lambda:now[0])
        signed_gold=json.loads((inputs/"E1/labs/integration/evidence/P08-r4/results.jsonl").read_bytes().splitlines()[0])["expected"]
        def put(side,subject,body,key=None):
            key=key or keys[body["issuer"]]
            raw=rfc8785.dumps(body)
            signature=key.sign(raw)
            with closing(sqlite3.connect(observation/(side+".sqlite"))) as db,db:
                db.execute("INSERT OR REPLACE INTO observation VALUES(?,?,?,?,?)",
                           (subject["tenant"],subject["id"],subject["revision"],raw,signature))
            return pin(body)
        def register(name,*,gold=None,artifact_rows=None,readback_rows=None,disposition="run",spec_change=None,
                     artifact_change=None,readback_change=None,omit=(),subject=None):
            gold=deepcopy(signed_gold if gold is None else gold)
            revision=1
            subject=subject or dict(tenant=tenant,kind="artifact",id=name,revision=revision)
            common=dict(subject_ref=subject,plan_digest=proposal["digest"],test_version=plan["parameter_values"]["test_version"],
                        watermark=plan["parameter_values"]["watermark"],collected_at=now[0],status="observed")
            artifact=dict(common,issuer="artifact-writer",rows=deepcopy(gold if artifact_rows is None else artifact_rows))
            artifact.update(artifact_change or {})
            source_pin=pin(artifact)
            readback=dict(common,issuer="receipt-reader",artifact_sha256=source_pin,rows=deepcopy(artifact["rows"] if readback_rows is None else readback_rows))
            readback.update(readback_change or {})
            spec=dict(subject_ref=subject,task_id=plan["task_id"],plan_ref=proposal["reference"],plan_digest=proposal["digest"],
                      test_version=common["test_version"],watermark=common["watermark"],validator="independent-qa",validator_version="m09-matched/1",
                      gold_sha256=pin(gold),artifact_sha256=source_pin,producer="artifact-writer",observer="receipt-reader",
                      public_keys={k:key.public_key().public_bytes_raw().hex() for k,key in keys.items()},valid_from=now[0]-60,
                      valid_until=now[0]+600,disposition=disposition)
            spec.update(spec_change or {})
            with closing(sqlite3.connect(authority_db)) as db,db:
                db.execute("INSERT INTO specification VALUES(?,?,?,?,?)",
                    (tenant,subject["id"],subject["revision"],rfc8785.dumps(spec),rfc8785.dumps(gold)))
            with closing(sqlite3.connect(registry_origin)) as db,db:
                reference(db,tenant,subject["kind"],subject["id"],subject["revision"],["independent-qa"],specification_sha256=pin(spec))
            if "artifact" not in omit:put("artifact",subject,artifact)
            if "readback" not in omit:put("readback",subject,readback)
            return subject,artifact,readback
        yield dict(validator=port,register=register,put=put,keys=keys,gold=signed_gold,proposal=proposal,registry=reg,
                   registry_origin=registry_origin,observation=observation,authority=authority_db,clock=now,plan_env=env)
