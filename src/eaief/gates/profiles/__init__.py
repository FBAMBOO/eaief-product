"""Current TaskSpec-bound sufficiency decisions and durable, bounded discovery."""
from contextlib import closing
from dataclasses import asdict
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import time

from jsonschema import Draft202012Validator, validators

from .wallet import DurableWallet


PINS = {
    "F11/f1/p04/gate.py": "158538babf73c89f42b3414b14be7c3f88ef623f8c47bb3b8b1cb79643d683d2",
    "F11/f1/p04/enrich.py": "03c01fcc087accd274fa86eb1e3d9eb70b6ddf20061c2f8dea96e59bb832f2c1",
    "F11/f1/p04/profile_pins.json": "da105232c2824e679e4b00ca3279d1f6de30dbbffb443169efcae720d5f342ea",
    "F11/contracts/requirement_profiles.json": "6a60f6e3fdcbc50a2d62416b9897f284f43f3ad462c42f19a6d7556c96c4d048",
    "F11/contracts/eaief.v2.schema.json": "7bbe5871d58556bbe292e715f7d66e6af60a1fab39b60f666261ea40bd38d6b7",
}


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def sha(value):
    return hashlib.sha256(value.encode()).hexdigest()


def load_engine(path):
    name = "_eaief_signed_profile_" + path.stem
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class ProfileGate:
    def __init__(self, verified, authority_db, ledger_db, *, token, clock=time.time):
        verified = Path(verified)
        for name, expected in PINS.items():
            if hashlib.sha256((verified / name).read_bytes()).hexdigest() != expected:
                raise ValueError("profile input digest mismatch: " + name)
        self.engine = load_engine(verified / "F11/f1/p04/gate.py")
        self.loop = load_engine(verified / "F11/f1/p04/enrich.py")
        profiles = json.loads((verified / "F11/contracts/requirement_profiles.json").read_bytes())
        self.registry = {(p["capability"], p["stage"]): p for p in profiles}
        definitions = json.loads((verified / "F11/contracts/eaief.v2.schema.json").read_bytes())["$defs"]
        strict = validators.extend(Draft202012Validator, type_checker=Draft202012Validator.TYPE_CHECKER.redefine(
            "integer",lambda checker,value: type(value) is int))
        self.requirement = strict({"$ref":"#/$defs/Requirement","$defs":definitions})
        self.authority = Path(authority_db).resolve().as_uri() + "?mode=ro"
        self.ledger = Path(ledger_db)
        if Path(authority_db).resolve() == self.ledger.resolve():
            raise ValueError("authority and reports require separate stores")
        if not isinstance(token, str) or not token.strip():
            raise PermissionError("missing session")
        self.token_hash, self.clock = sha(token), clock
        with closing(sqlite3.connect(self.ledger)) as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS reports(
                seq INTEGER PRIMARY KEY, context TEXT NOT NULL, serial INTEGER NOT NULL,
                source_pin TEXT NOT NULL, receipt TEXT UNIQUE NOT NULL, report TEXT NOT NULL);
              CREATE INDEX IF NOT EXISTS reports_by_scope ON reports(context,seq);
              CREATE TABLE IF NOT EXISTS reserves(
                budget_key TEXT NOT NULL, reservation TEXT NOT NULL, detail TEXT NOT NULL,
                PRIMARY KEY(budget_key,reservation));
              CREATE TABLE IF NOT EXISTS probes(
                seq INTEGER PRIMARY KEY, receipt TEXT NOT NULL, result TEXT NOT NULL);
            """)

    def _source(self, db, task, stage):
        row = db.execute("""SELECT t.tenant,t.subject,t.serial,t.document
            FROM grants g JOIN task_specs t USING(tenant,subject,task,stage)
            WHERE g.token_hash=? AND g.task=? AND g.stage=? AND g.enabled=1 AND g.expires>?""",
            (self.token_hash, task, stage, self.clock())).fetchone()
        if row is None:
            raise PermissionError("current TaskSpec unavailable for session")
        return row

    def _decision(self, doc, task, stage, tenant, subject, model_ids, proposal):
        required = {"binding", "caps", "evidence", "policy", "vector", "facts"}
        binding_fields = {"tenant", "subject", "task", "stage", "revision", "scope", "epoch", "purpose", "snapshot"}
        if (not isinstance(doc, dict) or not required.issubset(doc) or not isinstance(doc["binding"], dict)
                or not binding_fields.issubset(doc["binding"])):
            reason = "incomplete_task_specification"
            return {"decision":"NotEvaluated", "reason":reason, "binding":None, "results":{},
                    "gaps":[{"requirement":"TaskSpecification", "reason":reason, "owner":"M01",
                             "impact":"Stage requirements and authority are unavailable",
                             "resolution":"Supply the current complete task specification", "risk":"unknown"}],
                    "closures":dict.fromkeys(self.engine.CLOSURES, "not_evaluated")}
        b = self.engine.Binding(**doc["binding"])
        if (b.tenant, b.subject, b.task, b.stage) != (tenant, subject, task, stage):
            raise PermissionError("TaskSpec binding mismatch")
        if type(b.revision) is not int or b.revision < 1 or any(
                not isinstance(x,str) or not x.strip() for x in (b.tenant,b.task,b.subject,b.scope,b.epoch,b.purpose,b.snapshot)):
            raise ValueError("invalid task binding")
        def blocked(reason):
            return {"decision":"Blocked","reason":reason,"binding":asdict(b),"results":{},
                    "gaps":[],"closures":dict.fromkeys(self.engine.CLOSURES,"not_evaluated")}
        declarations = doc.get("obligations", {})
        if not isinstance(model_ids, (tuple,list)) or any(type(i) is not str or i not in declarations for i in model_ids):
            return blocked("unverified_proposed_obligation")
        additions = []
        for rid, att in declarations.items():
            rule = att.get("rule")
            if isinstance(rule,dict) and isinstance(rule.get("alternatives"),list) and [] in rule["alternatives"]:
                return blocked("unresolved_dependency")
            if (att.get("verified") is not True or encoded(att.get("binding")) != encoded(asdict(b))
                    or att.get("validator") == att.get("author") or not att.get("validator") or not att.get("author")
                    or not self.requirement.is_valid(rule) or rule["id"] != rid):
                return blocked("unverified_dynamic_definition")
            additions.append(att["rule"])
        if proposal is not None:
            try:
                baseline = self.engine.select(self.registry,doc["caps"],stage)
            except ValueError as error:
                return blocked(str(error))
            required = baseline | {r["id"]:r for r in additions}
            if (type(proposal) is not list or len(proposal)!=len(required)
                    or any(type(r) is not dict or type(r.get("id")) is not str for r in proposal)
                    or encoded({r["id"]:r for r in proposal})!=encoded(required)):
                return blocked("baseline_or_dynamic_definition_changed")
        evidence = doc["evidence"]
        # JSON boolean/integer equality can otherwise collapse typed binding fields inside signed input.
        if any(encoded(e.get("binding")) != encoded(asdict(b)) for rows in evidence.values() for e in rows):
            return blocked("evidence_binding_mismatch")
        if any(type(e.get(k)) not in (int,float) for rows in evidence.values() for e in rows for k in ("observed","expires")):
            return blocked("invalid_evidence_time")
        bound = encoded(asdict(b))
        def current_grant(w):
            return isinstance(w,dict) and encoded(w.get("binding")) == bound and type(w.get("expires")) in (int,float)
        waivers = [w for w in doc.get("waivers",()) if current_grant(w)]
        na = doc.get("na_grant")
        facts = doc["facts"].copy()
        expectation, approval = facts.get("current_binding"),facts.get("issued_approval")
        if expectation is not None or approval is not None:
            if (not isinstance(expectation,dict) or not isinstance(approval,dict)
                    or type(approval.get("revision")) is not int
                    or ("task_revision" in approval and encoded(approval["task_revision"]) != encoded(b.revision))
                    or type(expectation.get("task_revision")) is not int
                    or encoded(expectation.get("risk_vector")) != encoded(doc["vector"])
                    or encoded(approval.get("binding")) != encoded(expectation)
                    or any(not isinstance(expectation.get(k),dict) or type(expectation[k].get("revision")) is not int
                           for k in ("plan_ref","capability_ref","target_ref"))):
                facts.pop("issued_approval",None)
        report = self.engine.evaluate(self.registry, doc["caps"], b, evidence, doc["policy"],
                doc["vector"], facts, proposal=proposal, dynamic=additions, waivers=waivers,
                now=self.clock(), na_grant=na if current_grant(na) else None)
        report["risk"], report["risk_unknown"] = self.engine.risk_band(doc["vector"])
        return report

    def _evaluate(self, source, db, task, stage, model_ids, proposal):
        row = self._source(source,task,stage)
        tenant, subject, serial, document = row
        key, pin = encoded([tenant,subject,task,stage]), sha(document)
        previous = db.execute("SELECT serial,source_pin,report FROM reports WHERE context=? ORDER BY seq DESC LIMIT 1",(key,)).fetchone()
        if previous and (serial < previous[0] or serial == previous[0] and pin != previous[1]):
            raise PermissionError("current TaskSpec regressed or changed in place")
        doc = json.loads(document)
        report = self._decision(doc,task,stage,tenant,subject,model_ids,proposal)
        if self._source(source,task,stage) != row:
            raise PermissionError("TaskSpec changed during evaluation")
        receipt = sha(encoded([key,serial,pin,report]))
        reopened = bool(previous and previous[1] != pin and json.loads(previous[2])["decision"] in ("Blocked","NotEvaluated"))
        report.update(source_sha256=pin, receipt_id=receipt, source_revision=serial, reopened=reopened)
        persisted = db.execute("SELECT report FROM reports WHERE receipt=?", (receipt,)).fetchone()
        if persisted:
            return json.loads(persisted[0]), doc, row
        db.execute("INSERT INTO reports(context,serial,source_pin,receipt,report) VALUES(?,?,?,?,?)",
                   (key,serial,pin,receipt,encoded(report)))
        return report, doc, row

    def evaluate(self, task, stage, *, model_ids=(), proposal=None):
        with closing(sqlite3.connect(self.authority,uri=True)) as src, closing(sqlite3.connect(self.ledger)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return self._evaluate(src,db,task,stage,model_ids,proposal)[0]

    def enrich(self, task, stage):
        """Read only the trusted source's authorized metadata operations and persist their reserves."""
        with closing(sqlite3.connect(self.authority,uri=True)) as src, closing(sqlite3.connect(self.ledger)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            report, doc, row = self._evaluate(src,db,task,stage,(),None)
            if (report["decision"] == "NotEvaluated" or doc["policy"] != "permit" or
                    (report["decision"] == "Blocked" and report["reason"] != "unresolved_requirement")):
                denied = {"reason":"denied","outcome":"blocked","receipt":report["receipt_id"],"reads":[]}
                db.execute("INSERT INTO probes(receipt,result) VALUES(?,?)",(report["receipt_id"],encoded(denied)))
                return denied
            binding = self.engine.Binding(**doc["binding"])
            config = doc["probe"]
            budget_key = encoded([binding.tenant,binding.subject,binding.task,binding.revision])
            wallet = DurableWallet(self.loop,db,budget_key,config["budget"],encoded)
            reads = []
            port = self
            class NativeSource:
                def read(self, candidate, current, epoch):
                    if port._source(src,task,stage) != row:
                        return None
                    ids = src.execute("""SELECT requirement FROM probe_observations WHERE
                        tenant=? AND subject=? AND task=? AND scope=? AND epoch=? AND snapshot=? AND source=? AND query=?""",
                        (current.tenant,current.subject,task,current.scope,epoch,current.snapshot,candidate["source"],candidate["query"])).fetchall()
                    reads.append({"source":candidate["source"],"query":candidate["query"],"count":len(ids)})
                    return {r[0] for r in ids}
            gaps = [g["requirement"] for g in report["gaps"]]
            if report["decision"] == "Blocked" and not gaps:
                gaps = ["unresolved_gate"]
            result = self.loop.run_loop(binding,config["candidates"],gaps,wallet,NativeSource(),
                         current_epoch=binding.epoch,max_rounds=config["max_rounds"],deadline=config["deadline"],
                         no_progress=config["no_progress"], signal=config.get("signal"))
            result.update(receipt=report["receipt_id"],reads=reads,used=wallet.refresh())
            db.execute("INSERT INTO probes(receipt,result) VALUES(?,?)", (report["receipt_id"],encoded(result)))
            if self._source(src,task,stage) != row:
                raise PermissionError("TaskSpec changed during discovery")
            return result

