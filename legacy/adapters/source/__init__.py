"""Read-only file, SQL and loopback API ingestion under a live M02/M03 delegation."""
from contextlib import closing
from http.client import HTTPConnection
import json
from hashlib import sha256
from pathlib import Path
from time import time
from urllib.parse import urlencode

from ._ingestion import FileFeed, SQLFeed, Projection


class HttpFeed:
    def __init__(self, port, credential, limit):
        if type(port) is not int or not 0<port<=65535:
            raise ValueError("Invalid loopback source port")
        self.port,self.credential,self.limit=port,credential,limit

    def read(self, tenant, after):
        path="/changes?"+urlencode(dict(tenant=tenant,after=after))
        with closing(HTTPConnection("127.0.0.1",self.port,timeout=3)) as net:
            net.request("GET",path,headers={"Authorization":"Bearer "+self.credential})
            reply=net.getresponse()
            if reply.status!=200:
                raise PermissionError("Source declined the delegated read")
            raw=reply.read(self.limit+1)
        if len(raw)>self.limit:
            raise ValueError("Source response exceeded its configured bound")
        return json.loads(raw)


class NativeEvents:
    def __init__(self, feed):
        self.feed=feed

    def read(self, tenant, after):
        rows=self.feed.read(tenant,after)
        if not isinstance(rows,list):
            raise ValueError("Invalid native events")
        result=[]
        for row in rows:
            if (not isinstance(row,dict) or set(row)!={"cursor","tenant","id","version","kind","value"}
                    or row["tenant"]!=tenant or not isinstance(row["id"],str) or not row["id"]):
                raise ValueError("Native event violates the source contract")
            value=row["value"]
            if value is not None:
                value=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)
            result.append(dict(row,value=value))
        return result


class SourceSync:
    """The service binds the catalog, private projection, native root and credential provider at construction."""
    def __init__(self,catalog,projection,native_root,credentials):
        self.catalog=catalog
        self.root=Path(native_root).resolve()
        self.projection=Projection(projection)
        self.credentials=credentials
        self.projection.db.execute("""CREATE TABLE IF NOT EXISTS feed_health(source,tenant,principal,epoch,
               successful_syncs INTEGER NOT NULL, last_sync INTEGER NOT NULL, PRIMARY KEY(source,tenant,principal,epoch))""")
        self.projection.db.execute("""CREATE TABLE IF NOT EXISTS needs_reconciliation(source,tenant,principal,epoch,
               PRIMARY KEY(source,tenant,principal,epoch))""")

    def _grant(self):
        with self.catalog.registry._session() as (_,session):
            tenant,actor,_role=session
        now=int(time())
        result=self.catalog.resolve("@feed/"+actor,"feed",now,now)
        if result["status"]!="fact":
            raise PermissionError("No verified current source delegation")
        grant=result["value"]
        descriptor=grant["descriptor"]
        self.catalog.registry._check("SourceDescriptor",descriptor)
        epoch=grant["epoch"]
        if (type(epoch) is not int or not 0<epoch<2**53 or descriptor["acl_epoch"]!=str(epoch)
                or descriptor["id"]!=self.catalog.ref["id"] or descriptor["tenant"]!=tenant
                or descriptor["revision"]!=self.catalog.ref["revision"] or descriptor["state"]!="active"
                or grant["actor"]!=actor or type(grant["deletions_observable"]) is not bool):
            raise PermissionError("Source registration, identity or current epoch differs")
        origin=dict(actor=actor,source_epoch=descriptor["source_epoch"],connector=descriptor["connector_version"],
                    auth_ref=descriptor["auth_ref"],ref_revision=descriptor["revision"],protocol=grant["protocol"],
                    location=grant.get("location"),port=grant.get("port"),deletions=grant["deletions_observable"])
        namespace=actor+"@"+sha256(json.dumps(origin,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        binding=(descriptor["id"],tenant,namespace,epoch)
        return grant,binding,result["evidence"]["sha256"]

    def _current(self):
        grant,binding,witness=self._grant()
        self.projection.allow(*binding,True)
        self.projection.authorized(binding)
        return grant,binding,witness

    def _feed(self,grant):
        protocol=grant["protocol"]
        credential=self.credentials(grant["descriptor"]["auth_ref"])
        if not isinstance(credential,str) or not credential:
            raise PermissionError("Source credential reference is unavailable")
        if protocol=="loopback-http":
            limit=grant["max_response_bytes"]
            if type(limit) is not int or limit<=0:
                raise ValueError("Invalid source response bound")
            return HttpFeed(grant["port"],credential,limit)
        if protocol not in {"json-file","sqlite-readonly"}:
            raise ValueError("Unsupported native source")
        path=(self.root/grant["location"]).resolve()
        if not path.is_relative_to(self.root) or not path.is_file():
            raise ValueError("Source is outside the declared native resource root")
        return FileFeed(path) if protocol=="json-file" else SQLFeed(path)

    def _check_again(self,expected):
        grant,binding,witness=self._grant()
        if (binding,witness)!=expected:
            raise PermissionError("Source authority changed during the operation")
        self._feed(grant)

    def _descriptor(self,grant,binding):
        row=self.projection.db.execute("""SELECT cursor FROM checkpoints
            WHERE source=? AND tenant=? AND principal=? AND epoch=?""",binding).fetchone()
        healthy=row and grant["deletions_observable"] and not self._needs_reconciliation(binding)
        return dict(grant["descriptor"],sync_cursor=str(row[0]) if row else None,health="healthy" if healthy else "unknown")

    def _needs_reconciliation(self,binding):
        return self.projection.db.execute("SELECT 1 FROM needs_reconciliation WHERE source=? AND tenant=? "
                                          "AND principal=? AND epoch=?",binding).fetchone() is not None

    def describe(self):
        grant,binding,witness=self._current()
        result=self._descriptor(grant,binding)
        self._check_again((binding,witness))
        return result

    def sync(self,*,full=False):
        if type(full) is not bool:
            raise ValueError("Expected a boolean reconciliation flag")
        grant,binding,witness=self._current()
        full=full or not grant["descriptor"]["supports_changes"]
        if self._needs_reconciliation(binding) and not full:
            raise ValueError("A complete source reconciliation is required")
        def before_commit():
            self._check_again((binding,witness))
            if full:
                self.projection.db.execute("DELETE FROM needs_reconciliation WHERE source=? AND tenant=? AND principal=? AND epoch=?",binding)
            elif self._needs_reconciliation(binding):
                raise ValueError("A complete source reconciliation is required")
            self.projection.db.execute("""INSERT INTO feed_health VALUES(?,?,?,?,1,?)
                ON CONFLICT(source,tenant,principal,epoch) DO UPDATE SET successful_syncs=successful_syncs+1,
                last_sync=excluded.last_sync""",(*binding,int(time())))
        try:
            output=self.projection.ingest(binding,NativeEvents(self._feed(grant)),grant["deletions_observable"],full,before_commit)
        except ValueError:
            if full:
                with self.projection.db:
                    self.projection.db.execute("INSERT OR IGNORE INTO needs_reconciliation VALUES(?,?,?,?)",binding)
            raise
        output["events"]=[{k:event[k] for k in ("cursor","id","version","kind")} for event in output["events"]]
        output["descriptor"]=self._descriptor(grant,binding)
        return output

    def snapshot(self):
        grant,binding,witness=self._current()
        if self._needs_reconciliation(binding):
            raise ValueError("A complete source reconciliation is required")
        feed=self._feed(grant)
        checkpoint=self._descriptor(grant,binding)["sync_cursor"]
        if grant["deletions_observable"] and checkpoint is not None and feed.read(binding[1],int(checkpoint)):
            self.sync()
        values=self.projection.snapshot(binding) if grant["deletions_observable"] else {}
        result={k:json.loads(v) for k,v in values.items()}
        self._check_again((binding,witness))
        if self._needs_reconciliation(binding):
            raise ValueError("A complete source reconciliation is required")
        return result

    def health(self):
        grant,binding,witness=self._current()
        row=self.projection.db.execute("""SELECT successful_syncs,last_sync FROM feed_health
                      WHERE source=? AND tenant=? AND principal=? AND epoch=?""",binding).fetchone()
        cursor=int(self._descriptor(grant,binding)["sync_cursor"] or 0)
        pending=NativeEvents(self._feed(grant)).read(binding[1],cursor)
        reportable=grant["deletions_observable"]
        result=dict(status=self._descriptor(grant,binding)["health"],synchronizations=row[0] if row else 0,
                    last_success=row[1] if row else None,source=binding[0],tenant=binding[1],
                    source_epoch=grant["descriptor"]["source_epoch"],cursor=cursor,
                    pending_events=len(pending),pending_tombstones=sum(r["kind"]=="delete" for r in pending) if reportable else None,
                    seconds_since_sync=max(0,int(time())-row[1]) if row else None)
        self._check_again((binding,witness))
        return result

    def close(self):
        self.projection.db.close()
