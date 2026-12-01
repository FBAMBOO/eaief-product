"""M03 temporal catalog, fed by a separately administered source and bound to a tenant login."""
from contextlib import contextmanager
from psycopg.types.json import Jsonb

from ._temporal import resolve as resolve_time, row_digest


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


class Catalog:
    def __init__(self, tenant_store, type_registry, source_ref):
        require(isinstance(source_ref,dict) and source_ref.get("kind")=="source","A typed source reference is required")
        self.store=tenant_store
        self.registry=type_registry
        self.ref=dict(source_ref)

    @contextmanager
    def _authorized(self, entity):
        require(isinstance(entity,str) and entity,"An explicit source entity ID is required")
        descriptor=self.registry.resolve(self.ref)
        mapping=descriptor.get("mappings")
        require(isinstance(mapping,dict) and mapping and all(isinstance(v,str) and v for v in mapping.values()),
                "Source has no declared field mapping")
        with self.store._session() as db:
            permitted=db.execute("""SELECT session_user::text, EXISTS(SELECT 1 FROM eaief_store.tenant_source
                WHERE tenant=session_user AND source_key=%s AND active),
                (SELECT count(*)=2 AND bool_and(relrowsecurity AND relforcerowsecurity
                    AND NOT pg_has_role(session_user,relowner,'MEMBER')) FROM pg_class
                 WHERE oid IN ('eaief_catalog.captured'::regclass, 'eaief_catalog.source_evidence'::regclass)),
                NOT has_any_column_privilege(session_user,'eaief_catalog.source_evidence','INSERT,UPDATE')
                AND NOT has_table_privilege(session_user,'eaief_catalog.source_evidence','DELETE,TRUNCATE')
                AND NOT has_any_column_privilege(session_user,'eaief_catalog.captured','UPDATE')
                AND NOT has_table_privilege(session_user,'eaief_catalog.captured','DELETE,TRUNCATE')
                """,(self.ref["id"],)).fetchone()
            if permitted!=(self.ref["tenant"],True,True,True):
                raise PermissionError("Source or authenticated catalog role is unavailable")
            yield db,mapping
            self.registry.resolve(self.ref)

    def _snapshot(self,entity,rows):
        vector=[[r[0],r[1],r[2]] for r in rows]
        result=dict(tenant=self.ref["tenant"],source=self.ref["id"],source_revision=self.ref["revision"],
                    entity=entity,watermark=vector[-1][0] if vector else 0)
        return dict(result,sha256=row_digest(dict(result,versions=vector)))

    def _rows(self,db,entity):
        return db.execute("""SELECT c.ordinal,c.revision,c.source_digest,c.body,c.locator,
                     coalesce(e.attested AND e.body=c.body AND e.locator=c.locator,false),
                     coalesce(e.authorized AND e.body=c.body AND e.locator=c.locator,false)
                     AND NOT EXISTS(SELECT 1 FROM eaief_catalog.source_evidence t
                         WHERE (t.tenant,t.source_key,t.entity_id)=(c.tenant,c.source_key,c.entity_id)
                           AND t.revision>=c.revision AND t.body->'active'='false'::jsonb
                           AND t.body->'field'=c.body->'field')
                FROM eaief_catalog.captured c LEFT JOIN eaief_catalog.source_evidence e
                USING(tenant,source_key,entity_id,revision,source_digest)
                WHERE c.tenant=session_user AND c.source_key=%s AND c.entity_id=%s ORDER BY c.ordinal""",
                          (self.ref["id"],entity)).fetchall()

    def capture(self,entity,revision):
        """Append only records whose bytes match the source witness for this exact revision."""
        require(type(revision) is int and 0<revision<2**63,"Invalid source revision")
        with self._authorized(entity) as (db,mapping):
            source=self.ref["id"]
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,2))",(row_digest([self.ref["tenant"],source,entity]),))
            records=db.execute("""SELECT source_digest,body,locator FROM eaief_catalog.source_evidence
                     WHERE tenant=session_user AND source_key=%s AND entity_id=%s AND revision=%s ORDER BY source_digest""",
                               (source,entity,revision)).fetchall()
            require(records,"Source revision is unavailable")
            previous=self._rows(db,entity)
            existing={r[2] for r in previous}
            ordinal=previous[-1][0] if previous else 0
            for digest,row,locator in records:
                require(row_digest(row)==digest and isinstance(locator,str) and locator and
                        all(row.get(k)==v for k,v in (("tenant",self.ref["tenant"]),("source",source),("id",entity)))
                        and type(row.get("version")) is int and row["version"]==revision
                        and row.get("field") in mapping,"Invalid source identity, provenance or field")
                require(type(row.get("active")) is bool and type(row.get("known")) is int
                        and type(row.get("valid_from")) is int and type(row.get("valid_until")) is int
                        and row["valid_from"]<row["valid_until"] and (row.get("known_until") is None or
                        type(row["known_until"]) is int and row["known"]<row["known_until"]),"Unusable lifecycle or time interval")
                if digest not in existing:
                    ordinal+=1
                    db.execute("""INSERT INTO eaief_catalog.captured(source_key,entity_id,ordinal,revision,source_digest,body,locator)
                                  VALUES(%s,%s,%s,%s,%s,%s,%s)""",(source,entity,ordinal,revision,digest,Jsonb(row),locator))
            return self._snapshot(entity,self._rows(db,entity))

    def snapshot(self,entity):
        with self._authorized(entity) as (db,_):
            return self._snapshot(entity,self._rows(db,entity))

    def resolve(self,entity,metric,as_of,known_at,*,snapshot=None):
        """Resolve a half-open valid and recorded interval under the current source authorization."""
        require(isinstance(metric,str) and metric and type(as_of) is int and type(known_at) is int,"Invalid catalog query")
        with self._authorized(entity) as (db,mapping):
            source=self.ref["id"]
            records=self._rows(db,entity)
            selected=records
            if snapshot is not None:
                require(isinstance(snapshot,dict) and type(snapshot.get("watermark")) is int,"Invalid snapshot")
                selected=[r for r in records if r[0]<=snapshot["watermark"]]
                require(self._snapshot(entity,selected)==snapshot,"Foreign or changed snapshot")
            evidence={}
            rows=[]
            for ordinal,revision,digest,body,locator,attested,permitted in records:
                if snapshot is not None and ordinal>snapshot["watermark"] and body.get("active") is not False:
                    continue
                if row_digest(body)!=digest:
                    return dict(status="degraded",reason="source_digest_changed")
                effective=body if permitted else dict(body,current_authorized=False)
                rows.append(effective)
                if attested and permitted:
                    evidence[digest]=dict(version=revision,source=source,entity=entity,sha256=digest,locator=locator)
            query=dict(tenant=self.ref["tenant"],source=source,id=entity,metric=metric,as_of=as_of,known_at=known_at)
            def resolve_with(witnesses):
                return resolve_time(rows,{source:mapping},{},query,verified_rows=witnesses)
            result=resolve_with(evidence)
            if result["status"] in {"fact","conflict"}:
                proofs=[proof for digest,proof in evidence.items() if resolve_with({digest})["status"]=="fact"]
                if result["status"]=="fact":
                    result["evidence"]=proofs[0]
                else:
                    result["candidates"]=proofs
            return dict(result,snapshot=self._snapshot(entity,selected))
