"""M03 relation candidates and durable consumer invalidations over authorized catalog facts."""
import json
import sqlite3
from eaief.catalog._temporal import row_digest


class Relations:
    def __init__(self,catalogs,state,profile,ontology=None):
        if not catalogs or profile not in {"none","partial","mature"} or (profile!="none" and ontology is None):
            raise ValueError("Unsupported relation authority or ontology profile")
        self.catalogs=dict(catalogs)
        self.ontology=ontology
        self.profile=profile
        self.session=self._identity()
        self.namespace=row_digest([*self.session,profile,sorted((k,v.ref) for k,v in catalogs.items()),
                                   ontology.ref if ontology and profile!="none" else None])
        self.db=sqlite3.connect(state)
        self.db.executescript("""CREATE TABLE IF NOT EXISTS source_refs(ns,source,entity,PRIMARY KEY(ns,source,entity));
            CREATE TABLE IF NOT EXISTS observed(ns,source,entity,digest,PRIMARY KEY(ns,source,entity));
            CREATE TABLE IF NOT EXISTS consumers(ns,use_id,query_digest,status,result_digest,PRIMARY KEY(ns,use_id));
            CREATE TABLE IF NOT EXISTS queries(ns,use_id,name,unit,grain,domain,as_of,known_at,PRIMARY KEY(ns,use_id));
            CREATE TABLE IF NOT EXISTS dependencies(ns,use_id,source,entity,PRIMARY KEY(ns,use_id,source,entity));
            CREATE TABLE IF NOT EXISTS invalidations(id INTEGER PRIMARY KEY,ns,use_id,cause,old_status);
        """)

    def _identity(self):
        sessions=set()
        sources=list(self.catalogs.items())
        if self.profile!="none":
            sources.append((self.ontology.ref["id"],self.ontology))
        for name,catalog in sources:
            with catalog.registry._session() as (_,identity):
                if name!=catalog.ref["id"] or identity[0]!=catalog.ref["tenant"]:
                    raise PermissionError("Catalog authority differs")
                sessions.add(tuple(identity[:2]))
        if len(sessions)!=1:
            raise PermissionError("Relation sources must share one tenant and principal")
        return sessions.pop()

    def observe(self,source,entity,revision):
        catalog=self.catalogs[source]
        snapshot=catalog.capture(entity,revision)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            key=(self.namespace,source,entity)
            old=self.db.execute("SELECT digest FROM observed WHERE ns=? AND source=? AND entity=?",key).fetchone()
            self.db.execute("INSERT OR IGNORE INTO source_refs VALUES(?,?,?)",(self.namespace,source,entity))
            if old!=(snapshot["sha256"],):
                active=self.db.execute("SELECT c.use_id,c.status,q.name,q.unit,q.grain,q.domain,q.as_of,q.known_at,"
                                       "EXISTS(SELECT 1 FROM dependencies d WHERE d.ns=c.ns AND d.use_id=c.use_id "
                                       "AND d.source=? AND d.entity=?) FROM consumers c LEFT JOIN queries q "
                                       "USING(ns,use_id) WHERE c.ns=? AND c.status!='invalidated'",(source,entity,self.namespace)).fetchall()
                rows=[]
                for use,status,name,unit,grain,domain,as_of,known_at,used in active:
                    if used or name is None:
                        rows.append((use,status))
                        continue
                    fact=self._read(catalog,entity,"relation",as_of,known_at)
                    terms=(name,unit,grain,domain)
                    if fact["status"]=="conflict" and self._matching_conflict(catalog,entity,fact,terms):
                        rows.append((use,status))
                    elif fact["status"]=="fact" and isinstance(fact["value"],dict) and tuple(
                            fact["value"].get(k) for k in ("name","unit","grain","domain"))==terms:
                        rows.append((use,status))
                self.db.executemany("INSERT INTO invalidations(ns,use_id,cause,old_status) VALUES(?,?,?,?)",
                                    [(self.namespace,u,"source_revision",s) for u,s in rows])
                self.db.executemany("UPDATE consumers SET status='invalidated' WHERE ns=? AND use_id=?",
                                    [(self.namespace,u) for u,_ in rows])
                self.db.execute("INSERT OR REPLACE INTO observed VALUES(?,?,?,?)",(*key,snapshot["sha256"]))
        return snapshot

    def _read(self,catalog,entity,metric,as_of,known_at):
        try:
            return catalog.resolve(entity,metric,as_of,known_at)
        except (PermissionError,ValueError):
            return {"status":"unavailable"}

    def _matching_conflict(self,catalog,entity,fact,terms):
        allowed={w["sha256"]:w for w in fact.get("candidates",[])}
        with catalog._authorized(entity) as (db,_):
            records=catalog._rows(db,entity)
        return [allowed[sha] for _,_,sha,body,_,verified,permitted in records if sha in allowed and verified and permitted
                and isinstance(body.get("value"),dict) and tuple(body["value"].get(k) for k in ("name","unit","grain","domain"))==terms]

    @staticmethod
    def _verified_root(facts,key):
        fields=("name","grain","unit","domain","value","identity","aggregation_sql")
        path=set()
        conflicting=False
        while key not in path:
            path.add(key)
            record=facts[key]
            value=record["value"]
            origin=value.get("origin")
            if origin is None:
                return record["evidence"]["sha256"],path,conflicting
            if not isinstance(origin,dict) or not all(isinstance(origin.get(k),str) for k in ("source","entity","sha256")):
                return None
            key=(origin["source"],origin["entity"])
            parent=facts.get(key)
            if not parent or parent["status"]!="fact" or parent["evidence"]["sha256"]!=origin["sha256"] or not isinstance(parent["value"],dict):
                return None
            if any(value.get(field)!=parent["value"].get(field) for field in fields):
                conflicting=True
        return None

    def evaluate(self,use,name,unit,grain,domain,as_of,known_at):
        terms=(name,unit,grain,domain)
        if self._identity()!=self.session or not all(isinstance(k,str) and k for k in (use,*terms)):
            raise ValueError("Explicit named context and an authenticated session are required")
        if type(as_of) is not int or type(known_at) is not int:
            raise ValueError("Explicit integral valid and recorded cutoffs are required")
        refs=list(self.db.execute("SELECT source,entity FROM source_refs WHERE ns=? ORDER BY source,entity",(self.namespace,)))
        facts={key:self._read(self.catalogs[key[0]],key[1],"relation",as_of,known_at) for key in refs}
        roots=set()
        identities=set()
        values={}
        witnesses=[]
        probes=[]
        read_mappings={}
        ambiguous=False
        formulas=set()
        missing_formula=False
        reviewed_identity=False
        dependencies=set()
        for key,fact in facts.items():
            if fact["status"]=="conflict":
                matches=self._matching_conflict(self.catalogs[key[0]],key[1],fact,terms)
                if matches:
                    ambiguous=True
                    dependencies.add(key)
                    witnesses.extend(matches)
                continue
            if fact["status"]!="fact":
                continue
            data=fact["value"]
            if not isinstance(data,dict) or tuple(data.get(k) for k in ("name","unit","grain","domain"))!=terms:
                continue
            dependencies.add(key)
            witness=fact["evidence"]
            chain=self._verified_root(facts,key)
            if chain is None:
                continue
            root,members,conflicting=chain
            dependencies.update(members)
            ambiguous=ambiguous or conflicting
            identity=data.get("identity")
            entity_key=json.dumps(key)
            if isinstance(identity,dict) and all(isinstance(identity.get(k),str) and identity[k] for k in ("namespace","id")):
                entity_key=json.dumps([identity["namespace"],identity["id"]],ensure_ascii=False)
            if self.profile!="none":
                occurrence="@mapping/"+json.dumps(key,ensure_ascii=False,separators=(",",":"))
                mapped=self._read(self.ontology,occurrence,"mapping",as_of,known_at)
                read_mappings[occurrence]=mapped
                probes.append({"source":key[0],"entity":key[1],"status":mapped["status"]})
                if mapped["status"]=="fact":
                    target=mapped["value"]
                    if isinstance(target,dict) and target.get("source_sha256")==witness["sha256"] and isinstance(target.get("canonical"),str) and target["canonical"]:
                        entity_key=json.dumps(["ontology",target["canonical"]],ensure_ascii=False)
                        reviewed_identity=True
                elif mapped["status"]=="conflict":
                    ambiguous=True
            # The two aggregations can return the same number on this sample. Compare their
            # authoritative definitions verbatim, preserving filters, literals and operator order.
            definition=data.get("aggregation_sql")
            if isinstance(definition,str) and definition.strip():
                formulas.add(definition.strip())
            else:
                missing_formula=True
                if "aggregation_sql" in data:
                    ambiguous=True
            roots.add(root)
            identities.add(entity_key)
            if data.get("value") is None:
                ambiguous=True
            else:
                values[row_digest(data["value"])]=data["value"]
            witnesses.append(witness)
        if len(formulas)>1:
            aggregation_comparison="incompatible"
            ambiguous=True
        elif missing_formula or not formulas:
            aggregation_comparison="unknown"
            # A reviewed entity mapping may retain a legacy entity-level candidate. Its
            # arithmetic equivalence remains unknown, and a mixed declaration cannot inherit it.
            if formulas or (len(roots)>1 and not reviewed_identity):
                ambiguous=True
        else:
            aggregation_comparison="matching" if len(roots)>1 else "single_definition"
        status=("conflict" if ambiguous or len(identities)>1 or len(values)>1 else "candidate" if roots else "no_evidence")
        result=dict(status=status,aggregation_comparison=aggregation_comparison,roots=sorted(roots),value=next(iter(values.values())) if status=="candidate" else None,
                    witnesses=witnesses,probes=probes,published=False,review_role="source_steward" if status=="conflict" else None)
        query=row_digest([*terms,as_of,known_at])
        digest=row_digest(result)
        if (any(self._read(self.catalogs[s],e,"relation",as_of,known_at)!=fact for (s,e),fact in facts.items())
                or any(self._read(self.ontology,e,"mapping",as_of,known_at)!=old for e,old in read_mappings.items())):
            raise PermissionError("Relation authority changed during this read")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            old=self.db.execute("SELECT query_digest,status,result_digest FROM consumers WHERE ns=? AND use_id=?",
                                (self.namespace,use)).fetchone()
            if old and old[0]!=query:
                raise ValueError("Existing consumer identity has another query")
            if old and old[1]!="invalidated" and old[2]!=digest:
                self.db.execute("INSERT INTO invalidations(ns,use_id,cause,old_status) VALUES(?,?,?,?)",
                                (self.namespace,use,"source_or_mapping_changed",old[1]))
            self.db.execute("INSERT OR REPLACE INTO consumers VALUES(?,?,?,?,?)",(self.namespace,use,query,status,digest))
            self.db.execute("INSERT OR REPLACE INTO queries VALUES(?,?,?,?,?,?,?,?)",(self.namespace,use,*terms,as_of,known_at))
            self.db.execute("DELETE FROM dependencies WHERE ns=? AND use_id=?",(self.namespace,use))
            self.db.executemany("INSERT INTO dependencies VALUES(?,?,?,?)",[(self.namespace,use,*k) for k in sorted(dependencies)])
        return result

    def reverse(self,source,entity):
        if self._identity()!=self.session:
            raise PermissionError("Session changed")
        return [r[0] for r in self.db.execute("SELECT use_id FROM dependencies WHERE ns=? AND source=? AND entity=? "
                                              "ORDER BY use_id",(self.namespace,source,entity))]

    def monitor(self):
        if self._identity()!=self.session:
            raise PermissionError("Session changed")
        return {"statuses":dict(self.db.execute("SELECT status,count(*) FROM consumers WHERE ns=? GROUP BY status",(self.namespace,))),
                "invalidations":[list(r) for r in self.db.execute("SELECT use_id,cause,old_status FROM invalidations "
                                                                  "WHERE ns=? ORDER BY id",(self.namespace,))]}

    def close(self):
        self.db.close()
