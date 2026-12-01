"""Live authorization for cached knowledge, scoped tombstone delivery and custody."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from time import monotonic_ns,time_ns

import rfc8785
from eaief.knowledge import positive,require


def initialize_projection(name,path):
    """Trusted provisioning of one independent consumer, never automatic during retry."""
    with closing(sqlite3.connect(path)) as db,db:
        db.executescript("""
         CREATE TABLE IF NOT EXISTS identity(singleton INTEGER PRIMARY KEY CHECK(singleton=1),consumer TEXT NOT NULL);
         CREATE TABLE IF NOT EXISTS projection(tenant,knowledge_id,revision INTEGER,scope BLOB,body BLOB NOT NULL,
             PRIMARY KEY(tenant,knowledge_id,revision));
        """)
        db.execute("INSERT OR IGNORE INTO identity VALUES(1,?)",(name,))
        require(db.execute("SELECT consumer FROM identity WHERE singleton=1").fetchone()==(name,),"Different consumer")


class KnowledgeConsumers:
    def __init__(self,knowledge,consumers,*,vault=None):
        self.knowledge=knowledge
        self.targets={name:Path(path).resolve() for name,path in consumers.items()}
        self.vault=Path(vault).resolve() if vault else knowledge.state.with_name(knowledge.state.name+".custody")
        paths=[*self.targets.values(),self.vault,knowledge.authority,knowledge.state]
        require(self.targets and len(paths)==len(set(paths)),"Distinct native consumer targets and custody store required")
        with closing(sqlite3.connect(knowledge.state)) as db:
            db.executescript("""
             CREATE TABLE IF NOT EXISTS consumer_receipts(tenant,knowledge_id,revision INTEGER,consumer,status,body BLOB,
                 PRIMARY KEY(tenant,knowledge_id,revision,consumer));
            """)
        with closing(sqlite3.connect(self.vault)) as db:
            db.executescript("""
             CREATE TABLE IF NOT EXISTS held(tenant,knowledge_id,revision INTEGER,scope BLOB,digest,body BLOB,order_ref,
                 PRIMARY KEY(tenant,knowledge_id,revision));
             CREATE TABLE IF NOT EXISTS custody_events(seq INTEGER PRIMARY KEY,tenant,knowledge_id,revision INTEGER,principal,operation,order_ref,reason,at INTEGER);
            """)

    def _connect(self,name,*,path=None,write=False):
        require(name in self.targets,"Unknown consumer")
        location=self.targets[name] if path is None else Path(path).resolve()
        db=sqlite3.connect(location.as_uri()+("?mode=rw" if write else "?mode=ro"),uri=True,timeout=5)
        try:
            require(db.execute("SELECT consumer FROM identity WHERE singleton=1").fetchone()==(name,),"Wrong consumer identity")
            return db
        except BaseException:
            db.close()
            raise

    def cache(self,name,key,revision,scope):
        with self.knowledge._session() as (state,_,login,_):
            # Hold the state read lock through projection commit so a completed withdrawal cannot be reinserted.
            self.knowledge._object(state,login[0],key,revision)
            original=self.knowledge.read(key,revision,scope)
            with closing(self._connect(name,write=True)) as db,db:
                db.execute("INSERT INTO projection VALUES(?,?,?,?,?) ON CONFLICT(tenant,knowledge_id,revision) DO UPDATE SET scope=excluded.scope,body=excluded.body",
                           (login[0],key,revision,rfc8785.dumps(scope),original))
            return sha256(original).hexdigest()

    def read(self,name,key,revision,scope):
        with self.knowledge._session() as (state,_,login,_):
            self.knowledge._object(state,login[0],key,revision)
            with closing(self._connect(name)) as db:
                row=db.execute("SELECT body FROM projection WHERE tenant=? AND knowledge_id=? AND revision=? AND scope=?",
                               (login[0],key,revision,rfc8785.dumps(scope))).fetchone()
            require(row and row[0]==self.knowledge.read(key,revision,scope),"No currently eligible source-matched cache entry")
            return row[0]

    def impact(self,key,revision):
        with self.knowledge._session() as (db,source,login,now):
            require(login[2] in {"security","publisher","custodian"},"Impact reader role required")
            meta,_=self.knowledge._object(db,login[0],key,revision)
            doc=self.knowledge._content(meta)
            world,_=self.knowledge._world(db,source,login,now,doc)
            receipts=dict(db.execute("SELECT consumer,status FROM consumer_receipts WHERE tenant=? AND knowledge_id=? AND revision=?",doc.key()))
            return dict(tenant=login[0],id=key,revision=revision,state=world.history[doc.key()][-1][0],
                        epoch=world.epochs[login[0]],consumers={name:receipts.get(name,"unobserved") for name in self.targets})

    def invalidate(self,key,revision):
        with self.knowledge._session(write=True) as (db,source,login,now):
            require(login[2] in {"security","publisher"},"Withdrawal processor role required")
            meta,_=self.knowledge._object(db,login[0],key,revision)
            doc=self.knowledge._content(meta)
            world,_=self.knowledge._world(db,source,login,now,doc)
            require(doc.key() in world.tombstones,"No authoritative withdrawal")
            events={}
            for name in self.targets:
                locator=(*doc.key(),name)
                previous=db.execute("SELECT body FROM consumer_receipts WHERE tenant=? AND knowledge_id=? AND revision=? AND consumer=?",locator).fetchone()
                try:
                    with closing(self._connect(name,write=True)) as target,target:
                        deleted=target.execute("DELETE FROM projection WHERE tenant=? AND knowledge_id=? AND revision=?",doc.key()).rowcount
                    with closing(self._connect(name)) as observed:
                        require(not observed.execute("SELECT 1 FROM projection WHERE tenant=? AND knowledge_id=? AND revision=?",doc.key()).fetchone(),"Committed native readback incomplete")
                    status="cleared"
                except (sqlite3.Error,PermissionError):
                    deleted=None
                    status="pending"
                if previous and json.loads(previous[0])["status"]==status and not deleted:
                    events[name]=json.loads(previous[0])
                    continue
                receipt=dict(tenant=doc.tenant,knowledge_id=key,content_revision=revision,consumer=name,
                             status=status,rows_removed=deleted,observed_at=now,tombstone_state_revision=len(world.history[doc.key()]),
                             observed_unix_ns=str(time_ns()),observed_monotonic_ns=str(monotonic_ns()))
                db.execute("INSERT INTO consumer_receipts VALUES(?,?,?,?,?,?) ON CONFLICT(tenant,knowledge_id,revision,consumer) DO UPDATE SET status=excluded.status,body=excluded.body",
                           (*locator,status,rfc8785.dumps(receipt)))
                events[name]=receipt
            if all(r["status"]=="cleared" for r in events.values()):
                db.execute("UPDATE documents SET body=NULL WHERE tenant=? AND knowledge_id=? AND revision=?",doc.key())
            return events

    def restore(self,name,backup):
        """Rebuild only the authenticated tenant's entries, with current source authority on each."""
        require(name in self.targets and Path(backup).resolve()!=self.targets[name],"A separate consumer backup is required")
        with self.knowledge._session() as (state,source,login,_),closing(self._connect(name,path=backup)) as old:
            require(login[2]=="reader","Scoped reader required")
            state.execute("SELECT count(*) FROM documents WHERE tenant=?",(login[0],)).fetchone()
            scopes={row[0] for row in source.execute("SELECT scope FROM native_scope WHERE tenant=? AND principal=? AND role=? AND enabled=1",login)}
            require(scopes,"No current restore scope")
            with closing(self._connect(name,write=True)) as target,target:
                target.execute("BEGIN IMMEDIATE")
                target.executemany("DELETE FROM projection WHERE tenant=? AND scope=?",[(login[0],scope) for scope in scopes])
                count=0
                for key,rev,scope,body in old.execute("SELECT knowledge_id,revision,scope,body FROM projection WHERE tenant=?",(login[0],)):
                    if scope not in scopes:continue
                    try:current=self.knowledge.read(key,rev,json.loads(scope))
                    except (PermissionError,ValueError):continue
                    if current!=body:continue
                    target.execute("INSERT INTO projection VALUES(?,?,?,?,?)",(login[0],key,rev,scope,body))
                    count+=1
                return count

    def _custody(self,mode,key,rev,scope,order_ref,reason=""):
        require(positive(rev) and isinstance(order_ref,str) and order_ref.strip() and
                (mode=="inspect" or isinstance(reason,str) and reason.strip()),"Specific current retention authority required")
        with self.knowledge._session() as (state,source,login,now):
            require(login[2]=="custodian","Dedicated custody role required")
            meta,original=self.knowledge._object(state,login[0],key,rev)
            doc=self.knowledge._content(meta)
            self.knowledge._world(state,source,login,now,doc)
            require(tuple(scope)==doc.scope,"Different retention scope")
            scope_bytes=rfc8785.dumps(scope)
            order=source.execute("""SELECT 1 FROM retention_order WHERE tenant=? AND knowledge_id=? AND revision=? AND scope=?
                AND principal=? AND operation=? AND order_ref=? AND enabled=1 AND valid_from<=? AND valid_until>?""",
                (*doc.key(),scope_bytes,login[1],mode,order_ref,now,now)).fetchone()
            require(order,"No matching retention order")
            with closing(sqlite3.connect(self.vault.as_uri()+"?mode=rw",uri=True)) as vault,vault:
                vault.execute("BEGIN IMMEDIATE")
                record=vault.execute("SELECT scope,digest,body,order_ref FROM held WHERE tenant=? AND knowledge_id=? AND revision=?",doc.key()).fetchone()
                if mode=="hold":
                    require(isinstance(original,bytes) and "sha256:"+sha256(original).hexdigest()==doc.content_digest,"Original unavailable for custody")
                    if record:
                        require(record==(scope_bytes,doc.content_digest,original,order_ref),"Conflicting retained subject")
                        return doc.content_digest
                    vault.execute("INSERT INTO held VALUES(?,?,?,?,?,?,?)",(*doc.key(),scope_bytes,doc.content_digest,original,order_ref))
                else:
                    require(record and record[0]==scope_bytes and record[1]==doc.content_digest and isinstance(record[2],bytes)
                            and "sha256:"+sha256(record[2]).hexdigest()==doc.content_digest,"Retained original unavailable")
                    if mode=="release":vault.execute("UPDATE held SET body=NULL WHERE tenant=? AND knowledge_id=? AND revision=?",doc.key())
                vault.execute("INSERT INTO custody_events(tenant,knowledge_id,revision,principal,operation,order_ref,reason,at) VALUES(?,?,?,?,?,?,?,?)",
                              (*doc.key(),login[1],mode,order_ref,reason,now))
                return record[2] if mode=="inspect" else doc.content_digest

    def hold(self,key,rev,scope,*,order_ref,reason):
        return self._custody("hold",key,rev,scope,order_ref,reason)

    def inspect_hold(self,key,rev,scope,*,order_ref):
        return self._custody("inspect",key,rev,scope,order_ref)

    def release_hold(self,key,rev,scope,*,order_ref,reason):
        return self._custody("release",key,rev,scope,order_ref,reason)
