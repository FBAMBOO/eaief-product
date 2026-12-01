"""Build and publish scoped SIM reports from admitted engineering plans and independently approved releases."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
from time import time
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785

from adapters.analytics import PYTHON_PIN

KINDS={"dbt","report","pipeline","tests"}
PATHS={"models/","reports/","pipelines/","tests/"}


def digest(raw):
    return sha256(raw).hexdigest()


def read_json(path):
    return json.loads(path.read_bytes())


class EngineeringReports:
    def __init__(self,planner,verified,native_python,validator_python,packages,schemas,workdir,authority,*,repository,repository_path,base_commit,sources,clock=time):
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
        self.clock=clock
        if digest(self.native.read_bytes())!=PYTHON_PIN:
            raise ValueError("Unqualified report build runtime")
        with closing(sqlite3.connect(self.ledger)) as db,db:
            db.executescript("""CREATE TABLE IF NOT EXISTS build(id TEXT PRIMARY KEY,folder TEXT NOT NULL,manifest BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS active(tenant TEXT,team TEXT,id TEXT NOT NULL,PRIMARY KEY(tenant,team));
            CREATE TABLE IF NOT EXISTS changes(seq INTEGER PRIMARY KEY,tenant TEXT,team TEXT,prior TEXT,next TEXT,verb TEXT,receipt BLOB);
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

    def build(self,reference):
        packet=self._plan(reference)
        self._check_checkout()
        for team in ("A","B"):self._access(reference["tenant"],team,"build")
        if set(self.sources)!={"v1","v2"}:raise ValueError("Expected paired watermarks")
        for source in self.sources.values():
            with self.planner.contexts.catalog.registry._session() as (_,session):
                if (source.tenant,source.actor)!=(session[0],session[1]):raise PermissionError("Source principal mismatch")
            if (source.dialect!="sqlite" or source.domain not in packet["plan"]["scope"]["domains"]
                or source.source_role not in {"sim-a-reader","sim-a-validator"}):raise PermissionError("Unqualified engineering input")
        folder=self.workdir/("build-"+uuid4().hex)
        folder.mkdir()
        job=dict(plan=packet,verified=str(self.verified),packages=str(self.packages),schemas=str(self.schemas),
                 sources={rev:dict(database=str(Path(s.database).resolve()),watermark=s.watermark) for rev,s in self.sources.items()})
        (folder/"job.json").write_bytes(rfc8785.dumps(job))
        for executable,module in [(self.native,"build.py"),(self.verifier,"verify.py")]:
            with (folder/(module+".log")).open("wb") as log:
                result=subprocess.run([executable,"-I","-B","-X","utf8",Path(__file__).with_name(module),folder],
                                      stdout=log,stderr=subprocess.STDOUT,timeout=360)
            if result.returncode:raise ValueError("Report build stopped at "+module+"; evidence "+str(folder))
        checks=read_json(folder/"verified.json")
        self._check_checkout()
        if checks["status"]!="pass" or self._plan(reference)["digest"]!=packet["digest"]:raise ValueError("Build validation unavailable")
        for team in ("A","B"):self._access(reference["tenant"],team,"build")
        manifest=dict(plan_ref=reference,plan_sha256=packet["digest"],base_commit=self.base,
                      verified_sha256=digest((folder/"verified.json").read_bytes()),outputs=checks["outputs"],
                      files={p.relative_to(folder).as_posix():digest(p.read_bytes()) for p in sorted(folder.rglob("*")) if p.is_file()})
        raw=rfc8785.dumps(manifest)
        build_id=digest(raw)
        with closing(sqlite3.connect(self.ledger)) as db,db:
            db.execute("INSERT INTO build VALUES(?,?,?)",(build_id,folder.name,raw))
        return dict(id=build_id,folder=folder,manifest=manifest)

    def change(self,reference,approval,ci_signature,release_signature):
        packet=self._plan(reference)
        fields={"plan_sha256","tenant","team","build","watermark","previous","verb","start","end"}
        if set(approval)!=fields or approval["plan_sha256"]!=packet["digest"] or approval["tenant"]!=reference["tenant"]:
            raise PermissionError("Wrong release approval binding")
        team,rev,verb=approval["team"],approval["watermark"],approval["verb"]
        if team not in ("A","B") or rev not in ("v1","v2") or verb not in ("deploy","rollback"):
            raise PermissionError("Unregistered release parameters")
        if any(type(approval[k]) is not int for k in ("start","end")) or not approval["start"]<=self.clock()<approval["end"]:
            raise PermissionError("Closed release window")
        tenant=reference["tenant"]
        self._access(tenant,team,"publish")
        raw=rfc8785.dumps(approval)
        with closing(sqlite3.connect(self.authority.as_uri()+"?mode=ro",uri=True)) as policy:
            keys=dict(policy.execute("SELECT role,public_key FROM role_key WHERE tenant=?",(tenant,)))
        if set(keys)!={"ci","release"} or keys["ci"]==keys["release"]:raise PermissionError("Independent release keys unavailable")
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
                if current==ident:return ident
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
            db.execute("INSERT OR IGNORE INTO image VALUES(?,?,?)",(ident,binding,content))
            db.execute("INSERT OR REPLACE INTO active VALUES(?,?,?)",(tenant,team,ident))
            db.execute("INSERT INTO changes(tenant,team,prior,next,verb,receipt) VALUES(?,?,?,?,?,?)",
                       (tenant,team,current,ident,verb,receipt))
        return ident

    def readback(self,reference,team,watermark):
        packet=self._plan(reference)
        tenant=reference["tenant"]
        self._access(tenant,team,"read")
        with closing(sqlite3.connect(self.ledger)) as db:
            row=db.execute("SELECT a.id,i.binding,i.content FROM active a JOIN image i ON i.id=a.id WHERE a.tenant=? AND a.team=?",
                           (tenant,team)).fetchone()
        if not row or digest(row[1])!=row[0]:raise ValueError("No attributable active report")
        binding=json.loads(row[1])
        if (binding["tenant"],binding["team"],binding["version"],binding["plan_ref"])!=(tenant,team,watermark,reference):
            raise PermissionError("Wrong active watermark or plan")
        if digest(row[2])!=binding["output"]["sha256"]:raise ValueError("Changed image")
        self._access(tenant,team,"read")
        if self._plan(reference)["digest"]!=packet["digest"]:raise PermissionError("Plan changed")
        return row[2]
