"""Versioned M02 registry for the authorized local SIM; policy and reference grants are provisioned separately."""
from contextlib import closing, contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from jsonschema import Draft202012Validator, FormatChecker
import rfc8785


def require(condition, code):
    if not condition:
        raise ValueError(code)


def digest(value):
    return "sha256:" + sha256(rfc8785.dumps(value)).hexdigest()


def references(value):
    if isinstance(value, dict):
        if {"tenant", "id", "revision", "kind"} <= value.keys():
            yield value
        for sub in value.values():
            yield from references(sub)
    elif isinstance(value, list):
        for sub in value:
            yield from references(sub)


def initialize(database):
    """Install empty local tables. Only the deployment authority may provision sessions, grants and references."""
    with closing(sqlite3.connect(database)) as db:
        db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf8"))


class TypeRegistry:
    def __init__(self, contracts_directory, database_path, token):
        pins = {"type_registry.json":"ab565493598b3a2eb271e125baa3062007081b16f751dfcb2fbb0ebef4e6982f",
                "eaief.v2.schema.json":"7bbe5871d58556bbe292e715f7d66e6af60a1fab39b60f666261ea40bd38d6b7"}
        docs = {}
        for name, expected in pins.items():
            raw = (Path(contracts_directory)/name).read_bytes()
            require(sha256(raw).hexdigest()==expected, "CONTRACT_DIGEST")
            docs[name] = json.loads(raw)
        self.types = {(r["type_id"],r["schema_version"]):r for r in docs["type_registry.json"]}
        self.defs = docs["eaief.v2.schema.json"]["$defs"]
        self.validators = {}
        self.uri = Path(database_path).resolve().as_uri()
        require(isinstance(token,str) and token, "UNAUTHENTICATED")
        self.credential = sha256(token.encode()).hexdigest()

    def _check(self, name, value):
        if name not in self.validators:
            self.validators[name] = Draft202012Validator({"$defs":self.defs,"$ref":"#/$defs/"+name},format_checker=FormatChecker())
        require(self.validators[name].is_valid(value), "INVALID_SCHEMA")
        rfc8785.dumps(value)

    @contextmanager
    def _session(self, write=False):
        with closing(sqlite3.connect(self.uri+("?mode=rw" if write else "?mode=ro"),uri=True,timeout=8)) as db, db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            session = db.execute("SELECT tenant,actor,role FROM session_binding WHERE token_sha=? AND environment='SIM' AND expires>unixepoch()",
                                 (self.credential,)).fetchone()
            require(session, "UNAUTHENTICATED")
            yield db, session

    @staticmethod
    def _permit(db, session, operation, resource):
        require(isinstance(resource,str) and resource, "INVALID_RESOURCE")
        grant = db.execute("SELECT 1 FROM resource_grant WHERE tenant=? AND actor=? AND operation=? AND resource=? AND expires>unixepoch()",
                           (*session[:2],operation,resource)).fetchone()
        require(grant, "PERMISSION_DENIED")

    def _ref(self, db, session, ref):
        self._check("ArtifactRef" if isinstance(ref,dict) and ref.get("kind")=="artifact" and "locator" in ref else "Ref",ref)
        require(type(ref["revision"]) is int and ref["tenant"]==session[0], "REFERENCE_HIDDEN")
        key = (ref["tenant"],ref["kind"],ref["id"],ref["revision"])
        found = db.execute("""SELECT r.body FROM ref_record r JOIN ref_reader g USING(tenant,kind,id,revision)
          WHERE r.tenant=? AND r.kind=? AND r.id=? AND r.revision=? AND r.revoked=0 AND g.actor=? AND g.expires>unixepoch()""",
                           (*key,session[1])).fetchone()
        require(found, "REFERENCE_HIDDEN")
        body = json.loads(found[0])
        require(isinstance(body,dict) and all(body.get(k)==v for k,v in ref.items()) and type(body["revision"]) is int, "INVALID_REFERENCE")
        return body

    def resolve(self, ref):
        with self._session() as (db, session):
            if isinstance(ref,dict) and ref.get("kind")=="information":
                self._check("Ref",ref)
                require(ref["tenant"]==session[0] and type(ref["revision"]) is int, "REFERENCE_HIDDEN")
                item = db.execute("SELECT body FROM information_revision WHERE tenant=? AND id=? AND revision=?",
                                  (ref["tenant"],ref["id"],ref["revision"])).fetchone()
                if item:
                    self._read(db,session,ref["id"],ref["revision"])
                    return json.loads(item[0])
            return self._ref(db,session,ref)

    def _qualified(self, db, session, record):
        key = (record["type_id"],record["schema_version"])
        definition = self.types.get(key)
        require(definition and record["taxonomy_tags"]==[definition["taxonomy"]], "UNREGISTERED_TYPE")
        expected = digest(self.defs[definition["payload_schema"].split("/")[-1]])
        require(record["tenant"]==session[0] and record["producer_ref"]==session[0]+":M02"
                and record["authority_scope"]["scope"]["environment"]=="SIM" and record["schema_digest"]==expected, "WRONG_TYPE_BINDING")
        source = self._ref(db,session,record["payload_schema_ref"])
        require(source["kind"]=="artifact" and source.get("digest")==expected, "WRONG_SCHEMA_REFERENCE")
        for ref in record["test_refs"]:
            proof = self._ref(db,session,ref)
            require(proof.get("status")=="pass" and proof.get("subject_digest")==expected
                    and proof.get("producer_ref")==session[0]+":M09", "UNVERIFIED_SCHEMA")
        if record["status"]=="registered":
            require(type(record["approved_revision"]) is int and record["approved_revision"]==record["revision"]
                    and record["test_refs"], "UNVERIFIED_REGISTRATION")

    def register(self, record):
        """Submit an immutable TypeRegistration revision against the separately provisioned qualification ledger."""
        self._check("TypeRegistration",record)
        require(type(record["revision"]) is int, "INVALID_REVISION")
        with self._session(True) as (db, session):
            self._permit(db,session,"register_type",record["type_id"])
            require(session[2]=="schema_steward", "PERMISSION_DENIED")
            self._qualified(db,session,record)
            key = (session[0],record["type_id"],record["schema_version"])
            revision, status = record["revision"],record["status"]
            encoded = rfc8785.dumps(record)
            last = db.execute("SELECT revision,status,body FROM type_revision WHERE tenant=? AND kind=? AND version=? ORDER BY revision DESC LIMIT 1",key).fetchone()
            if last and last[0]==revision:
                require(last[2]==encoded, "STALE_REVISION")
                return revision
            prior, previous_status = (last[0],last[1]) if last else (0,None)
            require(revision==prior+1 and status=={None:"proposed","proposed":"validated","validated":"registered","registered":"deprecated"}.get(previous_status), "STALE_REVISION")
            if last:
                original = json.loads(last[2])
                identity=("id","owner_ref","schema_digest","payload_schema_ref","authority_scope","retention","policy_ref","validator_version")
                require(all(original[k]==record[k] for k in identity), "TYPE_IDENTITY_CHANGED")
                if previous_status=="registered":
                    require(original["test_refs"]==record["test_refs"], "TYPE_QUALIFICATION_CHANGED")
            db.execute("INSERT INTO type_revision VALUES (?,?,?,?,?,?)",(*key,revision,status,encoded))
            return revision

    def _registered(self, db, session, kind, *, historical=False):
        row = db.execute("SELECT status,body FROM type_revision WHERE tenant=? AND kind=? AND version='2.0' ORDER BY revision DESC LIMIT 1",
                         (session[0],kind)).fetchone()
        require(row and (row[0]=="registered" or historical and row[0]=="deprecated"), "UNREGISTERED_TYPE")
        self._qualified(db,session,json.loads(row[1]))
        return self.types[kind,"2.0"]

    def _envelope(self, db, session, row, *, historical=False):
        required = {"namespace","id","revision","taxonomy","schema_version","type_id","payload"}
        require(isinstance(row,dict) and required<=row.keys()<=required|{"source_ref","evidence_refs"} and row["namespace"]==session[0]
                and type(row["revision"]) is int and row["revision"]>0 and isinstance(row["id"],str) and bool(row["id"])
                and row["schema_version"] in ("1.0","2.0") and isinstance(row["type_id"],str), "INVALID_ENVELOPE")
        definition = self._registered(db,session,row["type_id"],historical=historical)
        require(row["taxonomy"]==definition["taxonomy"], "WRONG_TAXONOMY")
        self._check(definition["payload_schema"].split("/")[-1],row["payload"])
        if "source_ref" in row or "evidence_refs" in row:
            self._check("Cmd_propose_information",dict(type=row["type_id"],type_version="2.0",content=row["payload"],
                        source_ref=row.get("source_ref"),evidence_refs=row.get("evidence_refs")))
        for ref in references(row):
            self._ref(db,session,ref)
        return list(references(row))

    def _insert(self, db, session, row):
        self._envelope(db,session,row)
        key = (session[0],row["id"])
        current = db.execute("SELECT revision FROM object_head WHERE tenant=? AND id=?",key).fetchone()
        encoded = rfc8785.dumps(row)
        if current:
            existing = db.execute("SELECT body FROM object_revision WHERE tenant=? AND id=? AND revision=?",(*key,row["revision"])).fetchone()
            require(current[0]==row["revision"] and existing and existing[0]==encoded,"STALE_REVISION")
        else:
            db.execute("INSERT INTO object_revision VALUES (?,?,?,?)",(*key,row["revision"],encoded))
            db.execute("INSERT INTO object_head VALUES (?,?,?)",(*key,row["revision"]))
        return row["revision"]

    def import_legacy(self, row, *, target_kind=None):
        with self._session(True) as (db,session):
            require(isinstance(row,dict) and row.get("schema_version")=="1.0", "UNSUPPORTED_SOURCE_VERSION")
            self._permit(db,session,"import_legacy",row.get("id"))
            tag = row.get("taxonomy")
            kinds = [kind for (kind,_),spec in self.types.items() if spec["taxonomy"]==tag]
            supplied = [x for x in (row.get("type_id"),row.get("type"),target_kind) if x is not None and x!=tag]
            if supplied:
                require(all(isinstance(x,str) and x==supplied[0] for x in supplied) and (supplied[0],"2.0") in self.types,"UNREGISTERED_TYPE")
                require(supplied[0] in kinds,"WRONG_TAXONOMY")
                kind = supplied[0]
            else:
                require(len(kinds)==1,"AMBIGUOUS_OR_UNKNOWN_TAXONOMY")
                kind = kinds[0]
            normalized = dict(row,type_id=kind)
            normalized.pop("type",None)
            revision = self._insert(db,session,normalized)
            raw = rfc8785.dumps(row)
            key = (session[0],row["id"],revision)
            db.execute("INSERT OR IGNORE INTO legacy_original VALUES (?,?,?,?)",(*key,raw))
            require(db.execute("SELECT raw FROM legacy_original WHERE tenant=? AND id=? AND revision=?",key).fetchone()==(raw,),"STALE_REVISION")
            return revision

    def propose(self, object_id, command):
        self._check("Cmd_propose_information",command)
        with self._session(True) as (db,session):
            self._permit(db,session,"propose_information",object_id)
            require(session[2] in ("connector","steward","agent") and command["type_version"]=="2.0","UNSUPPORTED_PROPOSAL")
            definition = self._registered(db,session,command["type"])
            row = dict(namespace=session[0],id=object_id,revision=1,taxonomy=definition["taxonomy"],schema_version="2.0",
                       type_id=command["type"],payload=command["content"],source_ref=command["source_ref"],evidence_refs=command["evidence_refs"])
            revision = self._insert(db,session,row)
            source = self._ref(db,session,command["source_ref"])
            profile = source.get("information_profile")
            required = {"source","authority_scope","temporal","access_policy_ref","sensitivity","owner","retention"}
            require(isinstance(profile,dict) and set(profile)==required
                    and profile["authority_scope"]["scope"]["environment"]=="SIM"
                    and object_id in profile["authority_scope"]["scope"]["resource_ids"]
                    and profile["source"].get("synthetic") is True and profile["source"].get("source_id")==source["id"],"UNQUALIFIED_SOURCE")
            binding = profile["authority_scope"]
            profile = dict(profile,authority_scope=dict(binding,scope=dict(binding["scope"],resource_ids=[object_id])))
            subject = dict(tenant=session[0],kind="information",id=object_id,revision=revision)
            obj = dict(profile,id=object_id,tenant=session[0],type=row["type_id"],revision=revision,type_version="2.0",schema_version="2.0",
                       subject_ref=subject,content=row["payload"],epistemic_status="assertion",evidence_refs=row["evidence_refs"],relationships=[],
                       dependencies=[],provenance=[],taxonomy_tags=[row["taxonomy"]],producer_ref=session[0]+":M02",lifecycle_state="raw",
                       trust_assessment=dict(status="unverified",rationale="Submitted proposal",method="schema only",independence_groups=[],validator_refs=[]),
                       quality=dict(status="unverified",checks=[],reasons=["Independent fact validation pending"]))
            self._check("InformationObject",obj)
            encoded = rfc8785.dumps(obj)
            key = (session[0],object_id,revision)
            db.execute("INSERT OR IGNORE INTO information_revision VALUES (?,?,?,?)",(*key,encoded))
            require(db.execute("SELECT body FROM information_revision WHERE tenant=? AND id=? AND revision=?",key).fetchone()==(encoded,),"STALE_REVISION")
            return obj

    def read_information(self, object_id, revision):
        with self._session() as (db,session):
            self._read(db,session,object_id,revision)
            item=db.execute("SELECT body FROM information_revision WHERE tenant=? AND id=? AND revision=?",(session[0],object_id,revision)).fetchone()
            require(item,"REFERENCE_HIDDEN")
            return json.loads(item[0])

    def capabilities(self):
        with self._session() as (db,session):
            rows = db.execute("""SELECT t.kind,t.version,t.revision,t.status FROM type_revision t
                JOIN resource_grant g ON g.tenant=t.tenant AND g.resource=t.kind
                WHERE g.tenant=? AND g.actor=? AND g.operation='register_type' AND g.expires>unixepoch()
                  AND t.revision=(SELECT max(v.revision) FROM type_revision v WHERE v.tenant=t.tenant AND v.kind=t.kind AND v.version=t.version)
                ORDER BY t.kind""",session[:2])
            return [dict(type_id=k,version=v,revision=r,status=s,taxonomy=self.types[k,v]["taxonomy"]) for k,v,r,s in rows]

    def _read(self, db, session, object_id, revision):
        self._permit(db,session,"read",object_id)
        require(type(revision) is int and revision>0, "INVALID_REVISION")
        saved = db.execute("SELECT body FROM object_revision WHERE tenant=? AND id=? AND revision=?",(session[0],object_id,revision)).fetchone()
        require(saved,"REFERENCE_HIDDEN")
        row = json.loads(saved[0])
        self._envelope(db,session,row,historical=True)
        return row

    def read(self, object_id, revision):
        with self._session() as (db,session):
            return self._read(db,session,object_id,revision)

    def _plan(self, db, session, object_id, revision):
        source = self._read(db,session,object_id,revision)
        require(source["schema_version"]=="1.0", "UNSUPPORTED_SOURCE_VERSION")
        after = dict(source,schema_version="2.0",revision=revision+1)
        refs = self._envelope(db,session,after)
        return dict(before_sha=digest(source),after_sha=digest(after),after=after,affected_refs=refs)

    def preview(self, object_id, revision):
        with self._session() as (db,session):
            self._permit(db,session,"migrate",object_id)
            return self._plan(db,session,object_id,revision)

    def migrate(self, object_id, revision, preview_sha, *, undo=False):
        require(type(undo) is bool,"INVALID_DIRECTION")
        with self._session(True) as (db,session):
            self._permit(db,session,"undo" if undo else "migrate",object_id)
            plan = self._plan(db,session,object_id,revision)
            require(digest(plan)==preview_sha, "STALE_PREVIEW")
            target = plan["after"]
            key = (session[0],object_id)
            old,new = (revision+1,revision) if undo else (revision,revision+1)
            head = db.execute("SELECT revision FROM object_head WHERE tenant=? AND id=?",key).fetchone()[0]
            saved = db.execute("SELECT body FROM object_revision WHERE tenant=? AND id=? AND revision=?",(*key,revision+1)).fetchone()
            encoded = rfc8785.dumps(target)
            require(not saved or saved[0]==encoded, "STALE_REVISION")
            require(not undo or saved, "MIGRATION_NOT_APPLIED")
            if head==new:
                require(saved,"STALE_REVISION")
                return "ALREADY_APPLIED"
            require(head==old,"STALE_REVISION")
            if not saved:
                db.execute("INSERT INTO object_revision VALUES (?,?,?,?)",(*key,revision+1,encoded))
            db.execute("UPDATE object_head SET revision=? WHERE tenant=? AND id=?",(new,*key))
            event = "RESTORED" if undo else "MIGRATED"
            db.execute("""INSERT INTO migration_event(tenant,actor,id,before_revision,after_revision,target_type,event,refs,before_sha,after_sha)
                          VALUES (?,?,?,?,?,?,?,?,?,?)""",(*session[:2],object_id,old,new,target["type_id"],event,rfc8785.dumps(plan["affected_refs"]),
                         plan["after_sha"] if undo else plan["before_sha"],plan["before_sha"] if undo else plan["after_sha"]))
            return event
