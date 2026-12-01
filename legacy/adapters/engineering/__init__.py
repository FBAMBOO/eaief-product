"""Build and publish scoped SIM reports from admitted engineering plans and independently approved releases."""
from contextlib import closing
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import sqlite3
import subprocess
from time import monotonic, sleep, time
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785

from adapters.analytics import PYTHON_PIN
from adapters.analytics.periods import month_pair

KINDS={"dbt","report","pipeline","tests"}
PATHS={"models/","reports/","pipelines/","tests/"}


def digest(raw):
    return sha256(raw).hexdigest()


def read_json(path):
    return json.loads(path.read_bytes())


class WatermarkUnavailable(ValueError):
    def __init__(self, observation):
        super().__init__("No authorized report source at the requested watermark")
        self.observation = observation


class _SubscriptionPolicyDenied(PermissionError):
    """A subscriber decision that requires a publisher-owned audit receipt."""


def observed_watermark(path):
    """Read the same three physical tables in one snapshot as the report builder."""
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro", uri=True, timeout=0)) as db:
            db.execute("BEGIN")
            data = {name: db.execute("SELECT * FROM "+name+" ORDER BY rowid").fetchall()
                    for name in ("work_fact", "time_fact", "employee_dim")}
        return digest(json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())
    except (sqlite3.DatabaseError, ValueError, TypeError):
        return None


def components(names,legacy):
    if not names or len(set(names))!=len(names) or any(not isinstance(n,str) or not n.strip() or
        any(c=="/" or ord(c)<32 for c in n) for n in names):
        raise ValueError("Registered output identifiers must be unique printable names without '/'")
    return {name:name if name in legacy else "id_"+digest(name.encode("utf8")) for name in names}


class EngineeringReports:
    def __init__(self,planner,verified,native_python,validator_python,packages,schemas,workdir,authority,*,repository,repository_path,base_commit,sources,clock=time,
                 teams=("A","B"),months=("2026-10","2026-11"),cutoff=20,watermark_policies=None):
        self.planner=planner
        self.verified=Path(verified).resolve()
        self.native=Path(native_python).resolve()
        self.verifier=Path(validator_python).resolve()
        self.packages=Path(packages).resolve()
        self.schemas=Path(schemas).resolve()
        self.workdir=Path(workdir).resolve()
        self.workdir.mkdir(parents=True,exist_ok=True)
        self.ledger=self.workdir/"releases.sqlite"
        self.authority=Path(authority).resolve()
        self.repo=repository
        self.checkout=Path(repository_path).resolve()
        self.base=base_commit
        self.sources=dict(sources)
        self.watermark_policies={}
        for version, policy in (watermark_policies or {}).items():
            source=self.sources[version]
            wait,poll=policy["wait_seconds"],policy["poll_seconds"]
            if any(type(v) not in (int,float) or not isfinite(v) for v in (wait,poll)) or wait<0 or poll<=0:
                raise ValueError("Invalid report watermark wait or polling interval")
            snapshot=policy.get("snapshot")
            if snapshot is not None and any(getattr(source,k)!=getattr(snapshot,k) for k in
                    ("tenant","actor","domain","source_role","dialect","watermark")):
                raise PermissionError("Snapshot is outside the registered source scope or watermark")
            self.watermark_policies[version]=(wait,poll,snapshot)
        self.team_files=components(tuple(teams),("A","B"))
        self.version_files=components(tuple(self.sources),("v1","v2"))
        self.months=tuple(months)
        self.cutoff=cutoff
        if type(cutoff) is not int:raise ValueError("Expected an integer cutoff")
        month_pair(self.months,cutoff)
        self.clock=clock
        if digest(self.native.read_bytes())!=PYTHON_PIN:
            raise ValueError("Unqualified report build runtime")
        with closing(sqlite3.connect(self.ledger)) as db,db:
            db.executescript("""CREATE TABLE IF NOT EXISTS build(id TEXT PRIMARY KEY,folder TEXT NOT NULL,manifest BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS active(tenant TEXT,team TEXT,id TEXT NOT NULL,PRIMARY KEY(tenant,team));
            CREATE TABLE IF NOT EXISTS changes(seq INTEGER PRIMARY KEY,tenant TEXT,team TEXT,prior TEXT,next TEXT,verb TEXT,receipt BLOB);
            CREATE TABLE IF NOT EXISTS subscription_denial(seq INTEGER PRIMARY KEY,occurred_at REAL NOT NULL,
                scope_sha256 TEXT NOT NULL,reason TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS image(id TEXT PRIMARY KEY,binding BLOB NOT NULL,content BLOB NOT NULL);""")

    def _plan(self,reference):
        packet=self.planner.reopen(reference)
        plan=packet["plan"]
        if (packet["kind"]!="engineering" or plan["release_target"]!="isolated-worktree" or plan["environment"]!="SIM"
            or plan["scope"]["environment"]!="SIM" or plan["scope"]["purpose"]!="analysis"
            or plan["base_commit"]!=self.base or plan["repo_ref"]!=self.repo or set(plan["artifact_kinds"])!=KINDS
            or set(plan["allowed_paths"])!=PATHS or [r["id"] for r in plan["test_refs"]]!=["P08/keyed"]):
            raise PermissionError("Unqualified engineering target, revision, artifacts or tests")
        return packet

    def _check_checkout(self):
        def git(*args):
            return subprocess.check_output(["git","-C",self.checkout,*args],stderr=subprocess.DEVNULL)
        if git("rev-parse","HEAD").decode().strip()!=self.base or git("status","--porcelain","--","models","tests","reports/spec.json"):
            raise ValueError("Engineering repository or worktree changed")
        files=json.loads(Path(__file__).with_name("inputs.json").read_bytes())
        for name,expected in files.items():
            file=Path(name).name
            if "/dbt_design/" in name:
                key=("tests/" if file.startswith("test_") else "models/")+file
            elif name.endswith("/bridge/spec.json"):
                key="reports/spec.json"
            else:continue
            if digest(git("show",self.base+":"+key))!=expected:raise ValueError("Registered Git input differs: "+key)

    def _access(self,tenant,team,method):
        with self.planner.contexts.catalog.registry._session() as (_,session):
            owner,actor,_=session
        with closing(sqlite3.connect(self.authority.as_uri()+"?mode=ro",uri=True)) as db:
            enabled=db.execute("SELECT 1 FROM team_access WHERE tenant=? AND actor=? AND team=? AND method=?",
                               (tenant,actor,team,method)).fetchone()
        if owner!=tenant or not enabled:raise PermissionError("Report target outside current team grant")

    def _input_access(self,reference,packet,sources):
        for team in self.team_files:self._access(reference["tenant"],team,"build")
        for source in sources:
            with self.planner.contexts.catalog.registry._session() as (_,session):
                if (source.tenant,source.actor)!=(session[0],session[1]):raise PermissionError("Source principal mismatch")
            if (source.dialect!="sqlite" or source.domain not in packet["plan"]["scope"]["domains"]
                or source.source_role not in {"sim-a-reader","sim-a-validator"}):raise PermissionError("Unqualified engineering input")

    def resolve_watermark(self,reference,version,on_probe=None):
        """Wait within the registered budget and select only an exact approved source."""
        source=self.sources[version]
        wait,poll,snapshot=self.watermark_policies[version]
        self._input_access(reference,self._plan(reference),[source])
        started=monotonic()
        deadline=started+wait
        trace=[]

        def observe(registered,kind):
            self._input_access(reference,self._plan(reference),[registered])
            mark=observed_watermark(registered.database)
            trace.append(dict(kind=kind,elapsed_seconds=monotonic()-started,watermark=mark,
                              state="ready" if mark==source.watermark else "unknown"))
            if on_probe is not None:
                on_probe(dict(trace[-1]))
            return mark==source.watermark

        while not trace or monotonic()<deadline:
            if observe(source,"mirror"):
                return source,dict(version=version,requested=source.watermark,state="mirror",wait_seconds=wait,probes=trace)
            remaining=deadline-monotonic()
            if remaining>0:
                sleep(min(poll,remaining))
        if snapshot is not None and observe(snapshot,"snapshot"):
            return snapshot,dict(version=version,requested=source.watermark,state="snapshot",wait_seconds=wait,probes=trace)
        raise WatermarkUnavailable(dict(version=version,requested=source.watermark,state="incomplete",
                                       wait_seconds=wait,probes=trace))

    def build(self,reference):
        packet=self._plan(reference)
        self._check_checkout()
        self._input_access(reference,packet,self.sources.values())
        sources=dict(self.sources)
        observations={}
        for version in self.watermark_policies:
            sources[version],observations[version]=self.resolve_watermark(reference,version)
        folder=self.workdir/("build-"+uuid4().hex)
        folder.mkdir()
        if observations:
            (folder/"watermarks.json").write_bytes(rfc8785.dumps(observations))
        job=dict(plan=packet,verified=str(self.verified),packages=str(self.packages),schemas=str(self.schemas),
                 team_files=self.team_files,version_files=self.version_files,months=self.months,cutoff=self.cutoff,
                 sources={rev:dict(database=str(Path(s.database).resolve()),watermark=s.watermark) for rev,s in sources.items()})
        (folder/"job.json").write_bytes(rfc8785.dumps(job))
        for executable,module in [(self.native,"build.py"),(self.verifier,"verify.py")]:
            with (folder/(module+".log")).open("wb") as log:
                result=subprocess.run([executable,"-I","-B","-X","utf8",Path(__file__).with_name(module),folder],
                                      stdout=log,stderr=subprocess.STDOUT,timeout=360)
            if result.returncode:raise ValueError("Report build stopped at "+module+"; evidence "+str(folder))
        checks=read_json(folder/"verified.json")
        self._check_checkout()
        if checks["status"]!="pass" or self._plan(reference)["digest"]!=packet["digest"]:raise ValueError("Build validation unavailable")
        for team in self.team_files:self._access(reference["tenant"],team,"build")
        manifest=dict(plan_ref=reference,plan_sha256=packet["digest"],base_commit=self.base,
                      verified_sha256=digest((folder/"verified.json").read_bytes()),outputs=checks["outputs"],
                      files={p.relative_to(folder).as_posix():digest(p.read_bytes()) for p in sorted(folder.rglob("*")) if p.is_file()})
        raw=rfc8785.dumps(manifest)
        build_id=digest(raw)
        with closing(sqlite3.connect(self.ledger)) as db,db:
            db.execute("INSERT INTO build VALUES(?,?,?)",(build_id,folder.name,raw))
        return dict(id=build_id,folder=folder,manifest=manifest)

    def _release_authority(self,reference,approval):
        packet=self._plan(reference)
        fields={"plan_sha256","tenant","team","build","watermark","previous","verb","start","end"}
        if set(approval)!=fields or approval["plan_sha256"]!=packet["digest"] or approval["tenant"]!=reference["tenant"]:
            raise PermissionError("Wrong release approval binding")
        team,rev,verb=approval["team"],approval["watermark"],approval["verb"]
        if team not in self.team_files or rev not in self.version_files or verb not in ("deploy","rollback"):
            raise PermissionError("Unregistered release parameters")
        if any(type(approval[k]) is not int for k in ("start","end")) or not approval["start"]<=self.clock()<approval["end"]:
            raise PermissionError("Closed release window")
        tenant=reference["tenant"]
        self._access(tenant,team,"publish")
        with closing(sqlite3.connect(self.authority.as_uri()+"?mode=ro",uri=True)) as policy:
            keys=dict(policy.execute("SELECT role,public_key FROM role_key WHERE tenant=?",(tenant,)))
        if set(keys)!={"ci","release"} or keys["ci"]==keys["release"]:raise PermissionError("Independent release keys unavailable")
        return packet,keys

    def release_readiness(self,reference,approval,ci_signature,release_signature):
        """Validate the scoped plan, registered build and each available role signature without a release."""
        packet,keys=self._release_authority(reference,approval)
        raw=rfc8785.dumps(approval)
        missing=[]
        for role,sig in (("ci",ci_signature),("release",release_signature)):
            if sig:
                Ed25519PublicKey.from_public_bytes(keys[role]).verify(sig,raw)
            else:
                missing.append(role)
        with closing(sqlite3.connect(self.ledger.as_uri()+"?mode=ro",uri=True)) as db:
            row=db.execute("SELECT manifest FROM build WHERE id=?",(approval["build"],)).fetchone()
        if not row or digest(row[0])!=approval["build"] or json.loads(row[0])["plan_sha256"]!=packet["digest"]:
            raise ValueError("Unknown verified build")
        return dict(build=approval["build"],plan=packet["digest"],registered_roles=sorted(keys),missing=missing)

    def change(self,reference,approval,ci_signature,release_signature,*,revalidate=None):
        packet,keys=self._release_authority(reference,approval)
        team,rev,verb=approval["team"],approval["watermark"],approval["verb"]
        tenant=reference["tenant"]
        raw=rfc8785.dumps(approval)
        for role,sig in (("ci",ci_signature),("release",release_signature)):
            Ed25519PublicKey.from_public_bytes(keys[role]).verify(sig,raw)
        receipt=rfc8785.dumps(dict(approval=approval,ci=ci_signature.hex(),release=release_signature.hex()))
        with closing(sqlite3.connect(self.ledger)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            stored=db.execute("SELECT folder,manifest FROM build WHERE id=?",(approval["build"],)).fetchone()
            if not stored or digest(stored[1])!=approval["build"]:raise ValueError("Unknown verified build")
            folder=self.workdir/stored[0]
            manifest=json.loads(stored[1])
            if manifest["plan_sha256"]!=packet["digest"]:raise ValueError("Build belongs to another plan")
            if not folder.resolve().is_relative_to(self.workdir) or any(digest((folder/name).read_bytes())!=expected
                for name,expected in manifest["files"].items()):raise ValueError("Verified build material changed")
            output=manifest["outputs"][rev+"/"+team]
            content=(folder/output["path"]).read_bytes()
            if digest(content)!=output["sha256"]:raise ValueError("Workbook no longer matches verified evidence")
            binding=rfc8785.dumps(dict(build=approval["build"],tenant=tenant,team=team,version=rev,output=output,plan_ref=reference))
            ident=digest(binding)
            row=db.execute("SELECT id FROM active WHERE tenant=? AND team=?",(tenant,team)).fetchone()
            current=row[0] if row else None
            if db.execute("SELECT 1 FROM changes WHERE receipt=?",(receipt,)).fetchone():
                if current==ident:
                    if revalidate is not None:revalidate()
                    return ident
                raise ValueError("Superseded release approval")
            if current!=approval["previous"]:raise ValueError("Stale release pointer")
            if verb=="rollback" and not db.execute("SELECT 1 FROM changes WHERE tenant=? AND team=? AND next=?",(tenant,team,ident)).fetchone():
                raise ValueError("Rollback requires previously active image")
            self._access(tenant,team,"publish")
            with closing(sqlite3.connect(self.authority.as_uri()+"?mode=ro",uri=True)) as policy:
                if dict(policy.execute("SELECT role,public_key FROM role_key WHERE tenant=?",(tenant,)))!=keys:
                    raise PermissionError("Release keys changed")
            if self._plan(reference)["digest"]!=packet["digest"] or not approval["start"]<=self.clock()<approval["end"]:
                raise PermissionError("Release authorization changed")
            if revalidate is not None:revalidate()
            db.execute("INSERT OR IGNORE INTO image VALUES(?,?,?)",(ident,binding,content))
            db.execute("INSERT OR REPLACE INTO active VALUES(?,?,?)",(tenant,team,ident))
            db.execute("INSERT INTO changes(tenant,team,prior,next,verb,receipt) VALUES(?,?,?,?,?,?)",
                       (tenant,team,current,ident,verb,receipt))
        return ident

    def readback(self,reference,team,watermark,*,expected_image=None):
        packet=self._plan(reference)
        tenant=reference["tenant"]
        self._access(tenant,team,"read")
        with closing(sqlite3.connect(self.ledger)) as db:
            row=db.execute("SELECT a.id,i.binding,i.content FROM active a JOIN image i ON i.id=a.id WHERE a.tenant=? AND a.team=?",
                           (tenant,team)).fetchone()
        if not row or digest(row[1])!=row[0]:raise ValueError("No attributable active report")
        if expected_image is not None and row[0]!=expected_image:raise ValueError("Active report no longer matches the delivered image")
        binding=json.loads(row[1])
        if (binding["tenant"],binding["team"],binding["version"],binding["plan_ref"])!=(tenant,team,watermark,reference):
            raise PermissionError("Wrong active watermark or plan")
        if digest(row[2])!=binding["output"]["sha256"]:raise ValueError("Changed image")
        self._access(tenant,team,"read")
        if self._plan(reference)["digest"]!=packet["digest"]:raise PermissionError("Plan changed")
        return row[2]

    def deliver_subscription(self,reference,team,watermark,subscription):
        """Deliver the active signed workbook to one registered local subscriber, once per release event."""
        content=self.readback(reference,team,watermark)
        tenant=reference["tenant"]
        with self.planner.contexts.catalog.registry._session() as (_,session):
            _,actor,_=session
        try:
            return self._deliver_to_subscriber(reference,team,watermark,subscription,tenant,actor,content)
        except _SubscriptionPolicyDenied as refusal:
            scope=digest(rfc8785.dumps([tenant,actor,team,subscription]))
            with closing(sqlite3.connect(self.ledger.as_uri()+"?mode=rw",uri=True)) as audit,audit:
                audit.execute("INSERT INTO subscription_denial(occurred_at,scope_sha256,reason) VALUES(?,?,?)",
                              (self.clock(),scope,str(refusal)))
            raise

    def _deliver_to_subscriber(self,reference,team,watermark,subscription,tenant,actor,content):
        grant_query=("SELECT recipient,inbox,starts,ends,max_deliveries FROM report_subscription "
                     "WHERE tenant=? AND actor=? AND team=? AND subscription=?")
        args=(tenant,actor,team,subscription)
        with closing(sqlite3.connect(self.authority.as_uri()+"?mode=ro",uri=True)) as policy:
            if not policy.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='report_subscription'").fetchone():
                raise _SubscriptionPolicyDenied("No report subscriber is registered")
            grant=policy.execute(grant_query,args).fetchone()
        if not grant or not grant[2]<=self.clock()<grant[3]:
            raise _SubscriptionPolicyDenied("No active report subscription")
        destination=Path(grant[1])
        if not destination.is_absolute() or destination.resolve().anchor.startswith("\\\\"):
            raise _SubscriptionPolicyDenied("A registered local inbox is required")
        with closing(sqlite3.connect(self.ledger.as_uri()+"?mode=rw",uri=True)) as db,db:
            db.execute("ATTACH DATABASE ? AS auth",(self.authority.as_uri()+"?mode=ro",))
            db.execute("ATTACH DATABASE ? AS inbox",(destination.resolve().as_uri()+"?mode=rw",))
            if any(db.execute("PRAGMA "+name+".journal_mode").fetchone()[0]!="delete" for name in ("main","inbox")):
                raise ValueError("Atomic file delivery requires durable rollback journals")
            db.execute("PRAGMA main.synchronous=FULL")
            db.execute("PRAGMA inbox.synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS sent_subscription(tenant TEXT, subscription TEXT, release_seq INTEGER, "
                       "recipient TEXT NOT NULL, image TEXT NOT NULL, sha256 TEXT NOT NULL, PRIMARY KEY(tenant,subscription,release_seq))")
            latest=db.execute(grant_query.replace("FROM report_subscription","FROM auth.report_subscription"),args).fetchone()
            read_grant=db.execute("SELECT 1 FROM auth.team_access WHERE tenant=? AND actor=? AND team=? AND method='read'",
                                  (tenant,actor,team)).fetchone()
            if latest!=grant or not read_grant or db.execute("SELECT recipient FROM inbox.inbox_identity").fetchall()!=[(grant[0],)]:
                raise _SubscriptionPolicyDenied("Subscription or recipient changed")
            row=db.execute("SELECT c.seq,a.id,i.binding FROM active a JOIN image i ON i.id=a.id "
                           "JOIN changes c ON c.tenant=a.tenant AND c.team=a.team AND c.next=a.id "
                           "WHERE a.tenant=? AND a.team=? ORDER BY c.seq DESC LIMIT 1",(tenant,team)).fetchone()
            if not row or digest(row[2])!=row[1]:
                raise ValueError("Missing active release receipt")
            binding=json.loads(row[2])
            content_hash=digest(content)
            if (binding["plan_ref"],binding["version"],binding["output"]["sha256"])!=(reference,watermark,content_hash):
                raise _SubscriptionPolicyDenied("Active release changed before delivery")
            key=(tenant,subscription,row[0])
            previous=db.execute("SELECT team,recipient,version,image,content_sha256,workbook FROM inbox.report_delivery "
                                "WHERE tenant=? AND subscription=? AND release_seq=?",key).fetchone()
            journal=db.execute("SELECT recipient,image,sha256 FROM sent_subscription WHERE tenant=? AND subscription=? AND release_seq=?",
                               key).fetchone()
            payload=(team,grant[0],watermark,row[1],content_hash)
            if bool(previous)!=bool(journal) or previous and (previous[:5]!=payload or digest(previous[5])!=content_hash
                                                              or journal!=(grant[0],row[1],content_hash)):
                raise ValueError("Existing recipient receipt conflicts with active image")
            when=self.clock()
            if not grant[2]<=when<grant[3]:
                raise _SubscriptionPolicyDenied("Subscription window closed")
            if not previous:
                count=db.execute("SELECT count(*) FROM sent_subscription WHERE tenant=? AND subscription=?",key[:2]).fetchone()[0]
                if count>=grant[4]:
                    raise _SubscriptionPolicyDenied("Subscription delivery limit reached")
                db.execute("INSERT INTO inbox.report_delivery "
                           "(tenant,subscription,release_seq,team,recipient,version,image,content_sha256,delivered_at,workbook) "
                           "VALUES(?,?,?,?,?,?,?,?,?,?)",(*key,*payload,when,content))
                db.execute("INSERT INTO sent_subscription VALUES(?,?,?,?,?,?)",(*key,grant[0],row[1],content_hash))
        return dict(tenant=tenant,subscription=subscription,release_seq=row[0],image=row[1],sha256=content_hash)
