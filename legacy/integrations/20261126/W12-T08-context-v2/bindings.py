"""Resolve the deployed SIM policy mapping and formal M04 gaps for the current M05 reader."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from zipfile import ZipFile

from eaief.context import ContextService
from fixture import reference
from resource_context import canonical


def pinned_policy():
    with ZipFile(Path(__file__).parent) as archive:
        return json.loads(archive.read("policy-definition.json"))


def provision_policy(db,tenant,actor):
    definition=pinned_policy()
    db.execute("""CREATE TABLE resource_context_policy(tenant TEXT, actor TEXT, capability TEXT, business_version TEXT,
               acl_epoch INTEGER CHECK(acl_epoch>0), origin TEXT, enabled INTEGER CHECK(enabled IN(0,1)),
               PRIMARY KEY(tenant,actor,capability)) STRICT""")
    db.execute("INSERT INTO resource_context_policy VALUES(?,?,?,?,?,?,1)",
               (tenant,actor,"CAP-04",definition["business_version"],4,definition["dag_sha256"]))


def read_policy(database,principal):
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='resource_context_policy'").fetchone():
            raise PermissionError("No current CAP-04 descriptive policy")
        row=db.execute("""SELECT business_version,acl_epoch,origin FROM resource_context_policy
                          WHERE tenant=? AND actor=? AND capability='CAP-04' AND enabled=1""",
                       (principal["tenant"],principal["actor"])).fetchone()
    source=pinned_policy()
    if not row or row[0]!=source["business_version"] or type(row[1]) is not int or row[1]<1 or row[2]!=source["dag_sha256"]:
        raise PermissionError("Current source does not support the declared policy version")
    return dict(business_version=row[0],acl_epoch=row[1],dag_sha256=row[2],tenant=principal["tenant"],actor=principal["actor"])


class GapAuthority:
    """The M04 durably stored two blocked reports and a distinct qualified descriptive report."""
    def __init__(self,registry,gate,profile,policy,live,initial,staffing,descriptive):
        self.registry,self.gate,self.policy,self.live=registry,gate,policy,live
        self.profile=profile
        self.active=descriptive
        self.origins={"initial":initial,"staffing":staffing}
        self.refs={}
        with closing(sqlite3.connect(registry.uri+"?mode=rw",uri=True)) as db,db:
            for phase,report in self.origins.items():
                self._receipt(report)
                self.refs[phase]=[]
                for row in report["gaps"]:
                    gap=self._gap(report,row)
                    ref=reference(db,gap["tenant"],"gap",gap["id"],gap["revision"],[report["binding"]["subject"]],
                                  gap=gap,receipt_id=report["receipt_id"],source_sha256=report["source_sha256"],profile_id=profile["profile_id"])
                    self.refs[phase].append(ref)

    def _receipt(self,report):
        with closing(sqlite3.connect(Path(self.gate.ledger).as_uri()+"?mode=ro",uri=True)) as db:
            row=db.execute("SELECT report,serial,source_pin FROM reports WHERE receipt=?",(report["receipt_id"],)).fetchone()
        if not row or json.loads(row[0])!=report or (row[1],row[2])!=(report["source_revision"],report["source_sha256"]):
            raise PermissionError("No matching native M04 report")

    def _gap(self,report,row):
        b=report["binding"]
        identifier=sha256(canonical([report["receipt_id"],b,row["requirement"]])).hexdigest()
        source_revision=int(self.profile["profile_id"].rsplit("-r",1)[1])
        scope=dict(domains=[b["scope"]],environment="SIM",purpose=b["purpose"],resource_ids=[b["task"]],
                   data_classes=["internal"],constraints=["read-only resource comparison"])
        gap=dict(id=identifier,tenant=b["tenant"],task_id=b["task"],requirement_id=row["requirement"],reason=row["reason"],
                 blocking=True,impact=row["impact"],risk=str(row["risk"]),owner=row["owner"],resolution=row["resolution"],
                 state="open",stage=b["stage"],scope=scope,profile_revision=source_revision,producer_ref="M04",revision=report["source_revision"])
        self.registry._check("Gap",gap)
        return gap

    def resolve(self):
        if self.live()!=self.policy:raise PermissionError("Descriptive policy changed")
        task=self.active["binding"]["task"]
        now=self.gate.evaluate(task,"G2")
        if now!=self.active:raise PermissionError("Current M04 descriptive gate changed")
        for phase,r in self.origins.items():
            self._receipt(r)
            if r["binding"]!=now["binding"] or r["decision"]!="Blocked" or not r["gaps"]:
                raise PermissionError("Gap belongs to a different task, authority or source")
        items=[]
        for ref,row in zip(self.refs["staffing"],self.origins["staffing"]["gaps"],strict=True):
            record=self.registry.resolve(ref)
            if (record["gap"]!=self._gap(self.origins["staffing"],row) or record["receipt_id"]!=self.origins["staffing"]["receipt_id"]
                or record["source_sha256"]!=self.origins["staffing"]["source_sha256"] or record["profile_id"]!=self.profile["profile_id"]):
                raise PermissionError("The stored gap no longer agrees with its source report")
            items.append(dict(reference=ref,body=record["gap"],receipt_id=record["receipt_id"]))
        return dict(policy=self.policy,unresolved=items)

    def suffix(self):
        return canonical(self.resolve()).decode()


class ResourceBoundContext(ContextService):
    def __init__(self,*args,gaps):
        super().__init__(*args)
        self.gaps=gaps

    def _state(self,task,strategy):
        grant,auth,docs,semantic=super()._state(task,strategy)
        metadata=self.gaps.resolve()
        if (grant.get("prompt_suffix")!=canonical(metadata).decode() or grant["epoch"]!=metadata["policy"]["acl_epoch"]
            or auth["tenant"]!=metadata["policy"]["tenant"]):
            raise PermissionError("The current source grant does not cover these gap references or policy")
        return grant,auth,docs,sha256(canonical([semantic,metadata])).hexdigest()

    def _formal(self,task,strategy,grant,auth,docs,semantic,revision):
        actual=super()._formal(task,strategy,grant,auth,docs,semantic,revision)
        metadata=self.gaps.resolve()
        actual["unresolved_gap_refs"]=[g["reference"] for g in metadata["unresolved"]]
        actual["policy_epoch"]=metadata["policy"]["business_version"]
        self.catalog.registry._check("ContextPackage",actual)
        return actual
