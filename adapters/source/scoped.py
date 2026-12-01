"""Delegate a source-class operation to its native read-only authority."""
from contextlib import closing
from pathlib import Path
import sqlite3
from time import time

from ._source_port import OPERATIONS, SourceLedger, SourcePort, Unavailable, deletion_coverage


def resource(root,relative):
    if not isinstance(relative,str) or not relative or Path(relative).is_absolute():
        raise Unavailable("Expected a relative, registered source resource")
    path=(root/relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise Unavailable("Source resource unavailable")
    return path


class ScopedSource:
    def __init__(self,catalog,native_root,class_id,projector):
        self.catalog=catalog
        self.root=Path(native_root).resolve()
        self.class_id=class_id
        self.projector=projector
        self.closed=False

    def _authority(self):
        with self.catalog.registry._session() as (_,session):
            tenant,actor,_role=session
        now=int(time())
        report=self.catalog.resolve("@adapter/"+actor,"adapter",now,now)
        if report["status"]!="fact":
            raise Unavailable("Source-class delegation unavailable")
        grant=report["value"]
        if (grant.get("actor")!=actor or grant.get("class_id")!=self.class_id or grant.get("scope")!=self.class_id
                or type(grant.get("epoch")) is not int or grant["epoch"]<=0):
            raise Unavailable("Source-class scope or epoch unavailable")
        path=resource(self.root,grant.get("ledger"))
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as source:
            source.execute("BEGIN")
            row=source.execute("SELECT epoch,scope,allowed,(SELECT coalesce(max(seq),0) FROM events WHERE tenant=?) "
                               "FROM grants WHERE tenant=? AND principal=?",(tenant,tenant,actor)).fetchone()
            complete=bool(row) and deletion_coverage(source,tenant,self.class_id,row[3])
        if not row or row[:3]!=(grant["epoch"],self.class_id,1):
            raise Unavailable("Native source delegation unavailable")
        return path,tenant,actor,grant,report["evidence"]["sha256"],row[3],complete

    def call(self,op,key=None,after=0,needle=""):
        if self.closed:
            raise Unavailable("Source port is closed")
        op={"read":"fetch","changes":"change_feed"}.get(op,op)
        if op=="close":
            self.closed=True
            return "closed"
        if op not in OPERATIONS or type(after) is not int or after<0 or not isinstance(needle,str):
            raise Unavailable("Unsupported source command")
        before=self._authority()
        path,tenant,actor,grant,_,_,_=before
        def project(payload):
            payload=dict(payload,source_policy=grant.get("policy",{}))
            return self.projector(self.root,payload)
        port=SourcePort(path,tenant,actor,grant["epoch"],self.class_id,project)
        result=port.call(op,key,after,needle)
        if self._authority()!=before:
            raise Unavailable("Read authority or native evidence changed during the operation")
        return result
