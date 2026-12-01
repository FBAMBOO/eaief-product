"""Resource-scoped, isolated M16 deployment controller. Provision authority outside the request API."""
from contextlib import closing, nullcontext
from concurrent.futures import Future
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import sqlite3
from threading import Condition, Lock
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag


PROFILES = json.loads(Path(__file__).with_name("profiles.json").read_bytes())
ROLES = {"config_propose": "admin", "config_validate": "validator", "config_activate": "release_manager",
         "health": "auditor", "backup": "backup_operator", "restore_isolated": "restore_operator",
         "verify_restore": "validator", "restore_enable_traffic": "release_manager", "fixture_send": "broker"}
VARIABLE = {"application_version", "schema_version", "key_epoch", "rolls_back_revision"}


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(raw):
    return sha256(raw).hexdigest()


def initialize(database):
    with closing(sqlite3.connect(database)) as db:
        db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf8"))


class Denied(ValueError):
    """A refused operation. No mutation is committed except its decision audit."""


class Deployments:
    def __init__(self, database, tenant, snapshot_key, fixture_port=None):
        self.database = Path(database).resolve().as_uri() + "?mode=rw"
        self.tenant = tenant
        self.cipher = AESGCM(snapshot_key)
        if fixture_port is not None and (type(fixture_port) is not int or not 0 < fixture_port < 65536):
            raise ValueError("invalid local fixture port")
        self.port = fixture_port
        # SQLite permits one writer. Queue local callers before its cross-process busy retry.
        self._writer = Lock()
        self._session_connection = None
        self._health_lock = Condition()
        self._pending_health = []

    def _db(self, *, shared=False):
        db = sqlite3.connect(self.database, uri=True, timeout=15, check_same_thread=not shared)
        db.row_factory = sqlite3.Row
        return db

    def __enter__(self):
        """Keep the native connection alive for a bounded serving process."""
        with self._writer:
            if self._session_connection is not None:
                raise RuntimeError("Controller session already open")
            self._session_connection = self._db(shared=True)
        return self

    def __exit__(self, *exc):
        with self._writer:
            self._session_connection.close()
            self._session_connection = None

    def _connection(self):
        if self._session_connection is not None:
            return nullcontext(self._session_connection)
        return closing(self._db())

    def _authority(self, db, token_hash, profile, verb):
        row = db.execute("SELECT actor FROM authority WHERE token_hash=? AND tenant=? AND profile=? "
                         "AND role=? AND expires>? AND enabled=1",
                         (token_hash, self.tenant, profile, ROLES[verb], int(time.time()))).fetchone()
        if not row:
            raise Denied("DENIED_OR_NOT_FOUND")
        return row["actor"]

    def _request_state(self, db, profile, actor, key, signature):
        live = db.execute("SELECT * FROM live WHERE tenant=? AND profile=?", (self.tenant, profile)).fetchone()
        if live is None:
            raise Denied("DENIED_OR_NOT_FOUND")
        known = db.execute("SELECT signature,result FROM requests WHERE tenant=? AND profile=? "
                           "AND actor=? AND request_key=?", (self.tenant,profile,actor,key)).fetchone()
        if known and known["signature"] != signature:
            raise Denied("IDEMPOTENCY_CONFLICT")
        return live, known

    def command(self, token, profile, verb, previous, request_key, payload=None):
        if (not isinstance(token, str) or not isinstance(profile, str) or profile not in PROFILES or
                not isinstance(verb, str) or verb not in ROLES or type(previous) is not int or previous < 0 or
                not isinstance(request_key, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", request_key)):
            raise Denied("INVALID_REQUEST")
        auth = digest(token.encode())
        body = encode(payload)
        signature = digest(encode([verb, previous, digest(body)]))
        if verb == "health" and self._session_connection is not None:
            return self._health(auth, profile, previous, request_key, signature)
        with self._writer, self._connection() as db, db:
            db.execute("BEGIN IMMEDIATE")
            actor = None
            try:
                actor = self._authority(db, auth, profile, verb)
                live, known = self._request_state(db,profile,actor,request_key,signature)
                if known and verb != "health":
                    return json.loads(known["result"])
                if previous != live["revision"]:
                    raise Denied("STALE_REVISION")
                result = self._operate(db, profile, verb, live, auth, actor, payload)
                if verb != "health":
                    db.execute("INSERT INTO requests VALUES(?,?,?,?,?,?)",
                               (self.tenant,profile,actor,request_key,signature,encode(result)))
                verdict = "OK"
            except Denied as exc:
                db.rollback()
                db.execute("BEGIN IMMEDIATE")
                verdict = str(exc)
                result = None
            db.execute("INSERT INTO audit(tenant,profile,actor,verb,revision,request_key,signature,outcome) "
                       "VALUES(?,?,?,?,?,?,?,?)",(self.tenant,profile,actor,verb,previous,request_key,signature,verdict))
        if result is None:
            raise Denied(verdict)
        if verb == "fixture_send" and result.get("status") == "queued":
            return self._deliver(token, profile, actor, request_key, previous)
        return result

    def _health(self, auth, profile, previous, key, signature):
        # Read-only health responses still require a durable decision audit. Concurrent
        # callers can share its commit, each retaining its own authorization and outcome.
        future = Future()
        with self._health_lock:
            leader = not self._pending_health
            self._pending_health.append((auth, profile, previous, key, signature, future))
            if leader:
                self._health_lock.wait_for(lambda: len(self._pending_health) >= 4, timeout=.008)
                batch = self._pending_health
                self._pending_health = []
            elif len(self._pending_health) == 4:
                self._health_lock.notify()
        if leader:
            results = []
            try:
                with self._writer, self._connection() as db, db:
                    db.execute("BEGIN IMMEDIATE")
                    for token_hash, target, rev, tag, sig, waiter in batch:
                        actor = None
                        try:
                            actor = self._authority(db, token_hash, target, "health")
                            live, _ = self._request_state(db,target,actor,tag,sig)
                            if rev != live["revision"]:
                                raise Denied("STALE_REVISION")
                            value = self._operate(db, target, "health", live, token_hash, actor, None)
                            outcome = "OK"
                        except Denied as exc:
                            value, outcome = exc, str(exc)
                        db.execute("INSERT INTO audit(tenant,profile,actor,verb,revision,request_key,signature,outcome) "
                                   "VALUES(?,?,?,'health',?,?,?,?)", (self.tenant,target,actor,rev,tag,sig,outcome))
                        results.append((waiter, value))
            except BaseException as exc:
                for *_, waiter in batch:
                    waiter.set_exception(exc)
            else:
                for waiter, value in results:
                    if isinstance(value, Denied):
                        waiter.set_exception(value)
                    else:
                        waiter.set_result(value)
        return future.result()

    def _shape(self, profile, config):
        template = PROFILES[profile]
        if not isinstance(config, dict) or set(config) != set(template):
            raise Denied("INVALID_CONFIGURATION")
        if (encode({k:v for k,v in config.items() if k not in VARIABLE}) !=
                encode({k:v for k,v in template.items() if k not in VARIABLE})):
            raise Denied("POLICY_MISMATCH")
        if (type(config["key_epoch"]) is not int or not 1 <= config["key_epoch"] <= 2**31-1 or
                type(config["schema_version"]) is not int or type(config["application_version"]) is not str or
                not re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,2}", config["application_version"]) or
                (config["rolls_back_revision"] is not None and type(config["rolls_back_revision"]) is not int)):
            raise Denied("INVALID_CONFIGURATION")

    def _operate(self, db, profile, verb, live, auth, actor, data):
        ns = (self.tenant, profile)
        rev = live["revision"]
        if verb == "health":
            return {"revision": rev, "active": bool(rev), "candidate_sha256": live["sha"], "key_epoch": live["epoch"]}
        if verb in {"config_propose","config_validate","config_activate"}:
            self._shape(profile, data)
            raw = encode(data)
            pin = digest(raw)
            if data["key_epoch"] < live["epoch"]:
                raise Denied("RETIRED_KEY")
            if data["rolls_back_revision"] is not None:
                old = db.execute("SELECT body FROM history WHERE tenant=? AND profile=? AND revision=?",
                                 (*ns,data["rolls_back_revision"])).fetchone()
                if not old or any(json.loads(old[0])[k] != data[k] for k in ("schema_version","application_version")):
                    raise Denied("ROLLBACK_TARGET_MISMATCH")
            decisions = {}
            for row in db.execute("SELECT verb,auth FROM stages WHERE tenant=? AND profile=? AND rev=? AND pin=?",(*ns,rev,pin)):
                decisions[row["verb"]] = self._authority(db,row["auth"],profile,row["verb"])
            if verb != "config_propose" and "config_propose" not in decisions:
                raise Denied("APPROVAL_REQUIRED")
            if verb == "config_activate" and "config_validate" not in decisions:
                raise Denied("APPROVAL_REQUIRED")
            if actor in {a for v,a in decisions.items() if v != verb}:
                raise Denied("SEPARATION_REQUIRED")
            if verb == "config_validate":
                with closing(sqlite3.connect(":memory:")) as canary:
                    canary.execute("CREATE TABLE canary(id INTEGER PRIMARY KEY, revision INTEGER NOT NULL)")
                    if data["schema_version"] == 2:
                        canary.execute("ALTER TABLE canary ADD COLUMN generation INTEGER DEFAULT 1")
                    elif data["schema_version"] != 1:
                        raise Denied("MIGRATION_FAILED")
                    canary.execute("INSERT INTO canary(id,revision) VALUES(?,?)",(1,rev+1))
                    if canary.execute("SELECT revision FROM canary WHERE id=1").fetchone()[0] != rev+1:
                        raise Denied("MIGRATION_FAILED")
            if verb != "config_activate":
                db.execute("INSERT INTO stages VALUES(?,?,?,?,?,?) ON CONFLICT DO UPDATE SET auth=excluded.auth",
                           (*ns,rev,pin,verb,auth))
                return {"stage":verb, "candidate_sha256":pin, "previous":rev}
            db.execute("INSERT INTO history VALUES(?,?,?,?,?)",(*ns,rev+1,pin,raw))
            db.execute("UPDATE live SET revision=?,sha=?,body=?,epoch=? WHERE tenant=? AND profile=?",
                       (rev+1,pin,raw,data["key_epoch"],*ns))
            return {"stage":"active","revision":rev+1,"candidate_sha256":pin}
        if not rev:
            raise Denied("QUARANTINED")
        if verb == "fixture_send":
            if (not isinstance(data,dict) or set(data)!={"destination","key_epoch","label"} or
                    data["destination"] != "sim-local" or type(data["key_epoch"]) is not int or
                    data["key_epoch"] != live["epoch"] or not isinstance(data["label"],str) or
                    not re.fullmatch(r"[A-Za-z0-9-]{1,60}",data["label"]) or self.port is None):
                raise Denied("DENIED_OR_NOT_FOUND")
            return {"status":"queued", "label":data["label"], "key_epoch":live["epoch"]}
        if verb == "backup":
            inventory = {"tenant":self.tenant,"profile":profile,"revision":rev,"candidate_sha256":live["sha"],
                         "configuration":json.loads(live["body"])}
            nonce = os.urandom(12)
            blob = nonce + self.cipher.encrypt(nonce,encode(inventory),encode(ns))
            pin = digest(blob)
            db.execute("INSERT INTO backups VALUES(?,?,?,?)",(*ns,pin,blob))
            return {"encrypted_snapshot_ref":pin,"inventory_digest":digest(encode(inventory))}
        if not isinstance(data,str) or not re.fullmatch(r"[0-9a-f]{64}",data):
            raise Denied("INVALID_REFERENCE")
        if verb == "restore_isolated":
            row = db.execute("SELECT blob FROM backups WHERE tenant=? AND profile=? AND pin=?",(*ns,data)).fetchone()
            if not row or digest(row[0]) != data:
                raise Denied("SNAPSHOT_MISMATCH")
            try:
                snap = json.loads(self.cipher.decrypt(row[0][:12],row[0][12:],encode(ns)))
            except InvalidTag as exc:
                raise Denied("SNAPSHOT_MISMATCH") from exc
            if snap["tenant"] != ns[0] or snap["profile"] != profile or digest(encode(snap["configuration"])) != snap["candidate_sha256"]:
                raise Denied("SNAPSHOT_MISMATCH")
            self._verify_journal(db,ns,snap["revision"],snap["candidate_sha256"],live)
            target = digest(encode([*ns,data,rev,live["sha"]]))
            db.execute("INSERT OR IGNORE INTO recovery VALUES(?,?,?,?,?,?,?,?,NULL)",
                       (*ns,target,rev,live["sha"],live["body"],auth,"isolated"))
            db.execute("INSERT OR IGNORE INTO replay_anchor VALUES(?,?,?,?,?)",
                       (*ns,target,snap["revision"],snap["candidate_sha256"]))
            return {"isolation_ref":target,"state":"isolated","revision":rev}
        row = db.execute("SELECT * FROM recovery WHERE tenant=? AND profile=? AND ref=?",(*ns,data)).fetchone()
        if not row or row["revision"] != rev or row["pin"] != live["sha"] or digest(row["body"]) != live["sha"]:
            raise Denied("RECOVERY_BLOCKED")
        anchor=db.execute("SELECT revision,pin FROM replay_anchor WHERE tenant=? AND profile=? AND ref=?",(*ns,data)).fetchone()
        if not anchor:
            raise Denied("RECOVERY_BLOCKED")
        self._verify_journal(db,ns,anchor["revision"],anchor["pin"],live)
        restorer = self._authority(db,row["restorer"],profile,"restore_isolated")
        if actor == restorer:
            raise Denied("SEPARATION_REQUIRED")
        for request in db.execute("SELECT result FROM requests WHERE tenant=? AND profile=?", ns):
            if json.loads(request[0]).get("status") in {"unknown","queued"}:
                raise Denied("RECOVERY_BLOCKED")
        if verb == "verify_restore":
            db.execute("UPDATE recovery SET state='verified',validator=? WHERE tenant=? AND profile=? AND ref=?",
                       (auth,*ns,data))
            return {"validation_ref":data,"revision":rev}
        if row["state"] != "verified" or self._authority(db,row["validator"],profile,"verify_restore") == actor:
            raise Denied("APPROVAL_REQUIRED")
        db.execute("UPDATE recovery SET state='active' WHERE tenant=? AND profile=? AND ref=?", (*ns,data))
        db.execute("UPDATE live SET body=?,serving_ref=? WHERE tenant=? AND profile=?", (row["body"],data,*ns))
        return {"activation_ref":data,"revision":rev}

    def _verify_journal(self,db,ns,first,anchor,live):
        expected=first
        final=None
        for row in db.execute("SELECT revision,pin,body FROM history WHERE tenant=? AND profile=? AND revision>=? "
                              "ORDER BY revision",(*ns,first)):
            signature=digest(encode(["config_activate",expected-1,row["pin"]]))
            activation=db.execute("SELECT 1 FROM audit WHERE tenant=? AND profile=? AND verb='config_activate' "
                                  "AND revision=? AND signature=? AND outcome='OK'",(*ns,expected-1,signature)).fetchone()
            if (row["revision"]!=expected or digest(row["body"])!=row["pin"] or not activation or
                    (expected==first and row["pin"]!=anchor)):
                raise Denied("RECOVERY_BLOCKED")
            final=row["pin"]
            expected+=1
        if expected!=live["revision"]+1 or final!=live["sha"] or digest(live["body"])!=final:
            raise Denied("RECOVERY_BLOCKED")

    def _deliver(self, token, profile, actor, key, previous):
        ns = (self.tenant,profile)
        with self._writer, self._connection() as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._authority(db,digest(token.encode()),profile,"fixture_send")
            req = db.execute("SELECT result FROM requests WHERE tenant=? AND profile=? AND actor=? AND request_key=?",
                             (*ns,actor,key)).fetchone()
            effect = json.loads(req[0])
            active = db.execute("SELECT revision,epoch FROM live WHERE tenant=? AND profile=?", ns).fetchone()
            if active["revision"] != previous or active["epoch"] != effect["key_epoch"]:
                status = "denied"
            else:
                try:
                    with closing(HTTPConnection("127.0.0.1",self.port,timeout=2)) as conn:
                        conn.request("POST","/fixture",encode({"tenant":self.tenant,"profile":profile,
                                     "revision":previous,"request_key":key,"label":effect["label"]}))
                        response = conn.getresponse()
                        response.read()
                        status = "sent" if response.status == 204 else "unknown"
                except (OSError,HTTPException):
                    status = "unknown"
            result = {"status":status,"request_key":key}
            db.execute("UPDATE requests SET result=? WHERE tenant=? AND profile=? AND actor=? AND request_key=?",
                       (encode(result),*ns,actor,key))
            db.execute("INSERT INTO audit(tenant,profile,actor,verb,revision,request_key,signature,outcome) "
                       "VALUES(?,?,?,?,?,?,?,?)",(*ns,actor,"fixture_receipt",previous,key,digest(encode(effect)),status))
            return result
