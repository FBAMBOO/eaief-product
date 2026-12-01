"""Current source and gate-bound F11 context packages for the isolated model destination."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
from http.client import HTTPConnection
import json
import sqlite3
from time import time

from ._package import build,canonical,pin,reopen


def require(value,reason):
    if not value:
        raise ValueError(reason)


def timestamp(epoch):
    return datetime.fromtimestamp(epoch,timezone.utc).isoformat()


class ContextService:
    def __init__(self,catalog,profile_gate,database,tokenizer,resolve_credential,*,ranker=None):
        self.catalog=catalog
        self.gate=profile_gate
        self.database=database
        self.tokenize=tokenizer
        self.credential=resolve_credential
        self.ranker=ranker
        with closing(sqlite3.connect(database)) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS contexts(tenant,actor,id,revision INTEGER,task,strategy,
                       semantic_pin,package BLOB,PRIMARY KEY(tenant,actor,id,revision))""")

    def _authority(self,task):
        with self.catalog.registry._session() as (_,session):
            tenant,actor,role=session
        require(isinstance(task,str) and task and len(task)<=256,"A named task is required")
        now=int(time())
        fact=self.catalog.resolve("@context/"+actor+"/"+task,"context_grant",now,now)
        if fact["status"]!="fact":
            raise PermissionError("Missing current context authorization")
        grant=fact["value"]
        if (not isinstance(grant,dict) or grant.get("actor")!=actor or grant.get("task")!=task or grant.get("allow") is not True
                or grant.get("destination")!="SIM-local-model" or type(grant.get("epoch")) is not int or grant["epoch"]<1
                or type(grant.get("expires")) is not int or grant["expires"]<=now
                or type(grant.get("port")) is not int or not 0<grant["port"]<=65535):
            raise PermissionError("Context subject, epoch or destination unavailable")
        for key in ("token_budget","output_cap","as_of","known_at"):
            require(type(grant.get(key)) is int and grant[key]>=0,"Invalid context limit or instant")
        require(0<grant["output_cap"]<=grant["token_budget"]<=65536,"Insufficient or invalid context budget")
        for k in ("question","scope","stage","purpose","credential_ref","gate_snapshot"):
            require(isinstance(grant.get(k),str) and grant[k].strip(), "Missing authorized context field")
        require(isinstance(grant.get("prompt_suffix",""),str),"Invalid permitted task suffix")
        if "choice_options" in grant:
            from .choices import validate_choices
            validate_choices(grant)
        if "rate_comparison" in grant:
            from .rate_comparison import validate_comparison
            validate_comparison(grant["rate_comparison"])
        if "require_claim_evidence" in grant:
            require(type(grant["require_claim_evidence"]) is bool and "choice_options" in grant,
                    "Claim verification policy requires an authorized choice")
        if "claim_evidence" in grant:
            require("choice_options" in grant and isinstance(grant["claim_evidence"],dict),
                    "Claim verification requires an authorized choice and rule")
        if "claim_evidence" in grant or grant.get("require_claim_evidence"):
            require(grant.get("rate_comparison",{}).get("delivery")!="facts",
                    "A native claim decision and a directly delivered calculation require distinct grants")
        for k in ("required","entities"):
            v=grant.get(k)
            require(isinstance(v,list) and 0<len(v)<=1024 and all(isinstance(x,str) and x for x in v)
                    and len(v)==len(set(v)),"Invalid source list or hard requirements")
        gate=self.gate.evaluate(task,grant["stage"])
        expected=dict(tenant=tenant,subject=actor,task=task,stage=grant["stage"],scope=grant["scope"],
                      purpose=grant["purpose"],snapshot=grant["gate_snapshot"],epoch=str(grant["epoch"]))
        if gate["decision"]!="Ready" or any(gate["binding"].get(k)!=v for k,v in expected.items()):
            raise PermissionError("Current upstream gate does not authorize this context")
        return grant,dict(tenant=tenant,subject=actor,role=role,gate_sha256=gate["source_sha256"],
                          gate_revision=gate["source_revision"],grant_sha256=fact["evidence"]["sha256"],
                          grant_watermark=fact["snapshot"]["watermark"])

    def _confirm_sources(self,witnesses):
        entities=list(witnesses)
        hashes=[witnesses[e][1] for e in entities]
        with self.catalog._authorized(entities[0]) as (db,_):
            actual=db.execute("""SELECT d.entity,coalesce((SELECT max(ordinal) FROM eaief_catalog.captured version
                  WHERE version.tenant=session_user AND version.source_key=%s AND version.entity_id=d.entity),0),
                  e.attested AND e.authorized AND e.body=c.body AND e.locator=c.locator AND NOT EXISTS (
                    SELECT 1 FROM eaief_catalog.source_evidence t WHERE (t.tenant,t.source_key,t.entity_id)=
                      (e.tenant,e.source_key,e.entity_id) AND t.revision>=e.revision
                      AND t.body->'active'='false'::jsonb AND t.body->'field'=e.body->'field')
                FROM unnest(%s::text[],%s::text[]) AS d(entity,hash)
                LEFT JOIN eaief_catalog.captured c ON c.tenant=session_user AND c.source_key=%s
                      AND c.entity_id=d.entity AND c.source_digest=d.hash
                LEFT JOIN eaief_catalog.source_evidence e USING(tenant,source_key,entity_id,revision,source_digest)""",
                (self.catalog.ref["id"],entities,hashes,self.catalog.ref["id"])).fetchall()
        if len(actual)!=len(entities) or any(water!=witnesses[entity][0] or
                (witnesses[entity][1] is not None and valid is not True) for entity,water,valid in actual):
            raise PermissionError("The current source vector changed before use")

    def _state(self,task,strategy):
        grant,authority=self._authority(task)
        tenant=authority["tenant"]
        items=[]
        refs={}
        witnesses={"@context/"+authority["subject"]+"/"+task:(authority["grant_watermark"],authority["grant_sha256"])}
        for entity in grant["entities"]:
            fact=self.catalog.resolve(entity,"context_item",grant["as_of"],grant["known_at"])
            require(isinstance(fact.get("snapshot"),dict),"Unverifiable source snapshot")
            witnesses[entity]=(fact["snapshot"]["watermark"],fact["evidence"]["sha256"] if fact["status"]=="fact" else None)
            if fact["status"]!="fact":
                if fact["status"]=="conflict":
                    raise ValueError("Unresolved source conflict")
                continue
            row=fact["value"]
            if not isinstance(row,dict) or row.get("tenant")!=tenant or row.get("scope")!=grant["scope"] or row.get("approved") is not True:
                continue
            require(all(type(row.get(k)) is int for k in ("valid_from","valid_until","known")),"Unqualified source validity")
            if not row["valid_from"]<=grant["as_of"]<row["valid_until"] or row["known"]>grant["known_at"]:
                continue
            require(all(isinstance(row.get(k),str) and row[k].strip() for k in ("kind","unit","root","text")),"Missing source atoms")
            record={k:row[k] for k in ("tenant","scope","kind","unit","root","text","approved","valid_from","valid_until","known")}
            record["source_sha256"]=fact["evidence"]["sha256"]
            items.append(record)
            loc=dict(tenant=tenant,revision=fact["version"])
            refs[pin(record)]=dict(source_ref=dict(loc,kind="information",id=entity),
                      evidence_ref=dict(loc,kind="evidence",id=record["source_sha256"]),source_snapshot=fact["snapshot"]["sha256"])
        if self._authority(task)!=(grant,authority):
            raise PermissionError("Context authority changed during source reads")
        binding=dict(allow=True,destination=grant["destination"],epoch=grant["epoch"],tenant=tenant,scope=grant["scope"],
                     as_of=grant["as_of"],known_at=grant["known_at"],subject=authority["subject"],required=grant["required"])
        data=dict(epoch=grant["epoch"],items=items)
        base_strategy={"enhanced":"lexical","policy_scope":"full"}.get(strategy,strategy)
        compact=build(data,binding,grant["question"],base_strategy,multiple_rate_values="rate_comparison" in grant)
        hydrated=reopen(compact,data,binding)
        docs=[dict(r,semantic_sha256=pin(r),**refs[pin(r)]) for r in hydrated]
        if strategy=="policy_scope":
            from .policy import applicable_policy_rows
            require(grant["required"]==["policy_scope"],"Policy scope requires an authorized typed anchor")
            docs=applicable_policy_rows(docs)
        ranked=[]
        if strategy=="enhanced":
            require(self.ranker is not None and self.ranker.catalog.ref==self.catalog.ref
                    and isinstance(grant.get("rank_map"),dict),"Missing scoped optional rank authority")
            hit=self.ranker.lookup(self.ranker.namespace,grant["question"],grant["as_of"],grant["known_at"])
            require(hit["status"]=="ok" and hit["items"],"Unresolved optional retrieval")
            positions={}
            available={r["source_ref"]["id"] for r in docs}
            for item in hit["items"]:
                target=grant["rank_map"].get(str(item["id"]),{})
                require(target.get("descriptor_sha256")==item["evidence"]["sha256"] and target.get("entity") in available,
                        "Ranking requires an authorized, pinned native source")
                positions[target["entity"]]=len(positions)
                ranked.append(item["evidence"]["sha256"])
            docs.sort(key=lambda r:positions.get(r["source_ref"]["id"],len(positions)))
        self._confirm_sources(witnesses)
        semantic=pin(dict(strategy=strategy,compact=compact,authority=authority,refs=[refs[pin(r)] for r in hydrated],ranked=ranked))
        return grant,authority,docs,semantic

    def _formal(self,task,strategy,grant,auth,docs,semantic,revision):
        t=auth["tenant"]
        facts=[r["source_ref"] for r in docs]
        ev=[r["evidence_ref"] for r in docs]
        gate=dict(tenant=t,kind="gate",id=auth["gate_sha256"],revision=auth["gate_revision"])
        formal=dict(task_id=task,tenant=t,revision=revision,scope=dict(domains=[grant["scope"]],environment="SIM",purpose=grant["purpose"],
              resource_ids=[self.catalog.ref["id"]],data_classes=["internal"],constraints=["current-delegation"]),
              role=auth["role"],information_refs=facts,evidence_refs=ev,assumptions=[],unresolved_gap_refs=[],conflict_refs=[],
              policy_decision_refs=[],selection_log=[dict(ref=r["source_ref"],decision="pinned" if r["kind"] in grant["required"] else "selected",
                 reason="required native atom" if r["kind"] in grant["required"] else "permitted source field") for r in docs],
              compression=dict(strategy=strategy,semantic_sha256=semantic,retained_fields=["text","unit","scope","root"]),
              valid_until=timestamp(grant["expires"]),invalidators=["source_revision","subject","destination","policy_epoch","gate","expiry"],
              budget=dict(input_tokens=grant["token_budget"],output_tokens=grant["output_cap"],tool_calls=0,deadline=timestamp(grant["expires"]),
                         cost_minor_units=0,currency="XXX",rows=len(docs),rounds=1),
              visibility=dict(destination=grant["destination"],cost_observation="unavailable"),stage=grant["stage"],subject_ref=auth["subject"],
              snapshot_vector=[dict(source_id=r["source_ref"]["id"],version=str(r["source_ref"]["revision"]),
                  observed_at=timestamp(r["known"]),watermark=r["source_snapshot"],consistency="version_pinned",acl_epoch=str(grant["epoch"])) for r in docs],
              policy_epoch=str(grant["epoch"]),gate_ref=gate,pinned_refs=[r["source_ref"] for r in docs if r["kind"] in grant["required"]],
              tool_refs=[],producer_ref="M05",previous_revision=revision-1 if revision>1 else None)
        if strategy=="policy_scope":
            from .policy import policy_resolution
            resolution=policy_resolution(docs,formal["scope"],t,revision)
            for record in resolution["conflicts"]:
                self.catalog.registry._check("ConflictRecord",record)
                formal["conflict_refs"].append(dict(tenant=t,kind="conflict",id=record["id"],revision=revision))
            formal["compression"]["policy_resolution"]=resolution
        self.catalog.registry._check("ContextPackage",formal)
        return formal

    def prepare(self,task,query,strategy=None):
        if strategy is None:
            grant,_=self._authority(task)
            strategy="policy_scope" if grant["required"]==["policy_scope"] else "full"
        grant,auth,docs,semantic=self._state(task,strategy)
        require(query==grant["question"],"Query outside the approved TaskSpec")
        ident=task+"/"+strategy
        binding=(auth["tenant"],auth["subject"],ident)
        with closing(sqlite3.connect(self.database)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            prior=db.execute("SELECT revision,semantic_pin FROM contexts WHERE tenant=? AND actor=? AND id=? ORDER BY revision DESC LIMIT 1",binding).fetchone()
            if prior and prior[1]==semantic:
                rev=prior[0]
            else:
                rev=prior[0]+1 if prior else 1
                formal=self._formal(task,strategy,grant,auth,docs,semantic,rev)
                db.execute("INSERT INTO contexts VALUES(?,?,?,?,?,?,?,?)",(*binding,rev,task,strategy,semantic,canonical(formal)))
        return dict(tenant=auth["tenant"],kind="context",id=ident,revision=rev)

    def _open(self,ref):
        require(isinstance(ref,dict) and set(ref)=={"tenant","kind","id","revision"} and ref["kind"]=="context"
                and type(ref["revision"]) is int and ref["revision"]>0 and isinstance(ref["id"],str),"Invalid context reference")
        with self.catalog.registry._session() as (_,session):
            tenant,actor,_=session
        if tenant!=ref["tenant"]:
            raise PermissionError("Foreign context reference")
        with closing(sqlite3.connect(self.database)) as db:
            row=db.execute("SELECT task,strategy,semantic_pin,package FROM contexts WHERE tenant=? AND actor=? AND id=? AND revision=?",
                           (tenant,actor,ref["id"],ref["revision"])).fetchone()
        if row is None:
            raise PermissionError("Context reference unavailable")
        task,strategy,pinned,raw=row
        require(ref["id"]==task+"/"+strategy,"Context reference differs from its stored binding")
        grant,auth,docs,semantic=self._state(task,strategy)
        if semantic!=pinned:
            raise PermissionError("Current authority, source snapshot or semantics changed")
        context=json.loads(raw)
        expected=self._formal(task,strategy,grant,auth,docs,semantic,ref["revision"])
        if canonical(context)!=canonical(expected):
            raise PermissionError("Stored ContextPackage differs from the current source-bound object")
        if strategy in ("full","policy_scope"):
            lines=[canonical({k:r[k] for k in ("kind","text","unit","scope","root","valid_from","valid_until","known")}).decode() for r in docs]
        else:
            lines=[(r["root"]+" | " if strategy=="reference" else "")+r["text"]+
                   " [unit="+r["unit"]+", scope="+r["scope"]+", validity="+str(r["valid_from"])+".."+str(r["valid_until"])+"]" for r in docs]
        projection={}
        if "rate_comparison" in grant:
            from .rate_comparison import resolve_comparison
            facts=resolve_comparison(grant["rate_comparison"],docs)
            projection["rate_comparison"]=facts
            lines.append("Registered group-rate calculation: "+canonical({k:v for k,v in facts.items() if k!="witnesses"}).decode())
        prompt=("<|im_start|>user\nRead these authorized records.\n"+"\n".join(lines)+"\n"+grant["question"]+" "+
                grant.get("prompt_suffix","")+"<|im_end|>\n<|im_start|>assistant\n")
        if "choice_options" in grant:
            from .choices import fit_choice_prompt
            prompt,projection["choice_rendering"]=fit_choice_prompt(grant["question"],lines,grant["choice_options"],
                                                                    self.tokenize,grant["token_budget"]-grant["output_cap"])
        return grant,dict(context=context,documents=docs,semantic_sha256=semantic,prompt=prompt,**projection)

    def reopen(self,ref):
        return self._open(ref)[1]

    def native_dispositions(self, *, metadata_access=None, relation_service=None, report_service=None):
        """Bind provisioned MetadataAccess, Relations and EngineeringReports instances at application startup.

        Give request handlers the resulting service. Its operation methods accept scoped references and
        business arguments. Every action reopens the task and its approved source on this ContextService.
        """
        from .disposition import NativeDispositions
        return NativeDispositions(self,metadata_access=metadata_access,relation_service=relation_service,report_service=report_service)

    def read_policy_conflict(self,ref,conflict_ref):
        packet=self.reopen(ref)["context"]
        if conflict_ref not in packet["conflict_refs"]:
            raise PermissionError("Conflict unavailable in current context")
        resolution=packet["compression"]["policy_resolution"]
        return next(record for record in resolution["conflicts"] if record["id"]==conflict_ref["id"])

    def read_register_quantity(self,ref,field,unit):
        """Resolve a structured scalar against the current task, scope and source witnesses."""
        from .quantity import _resolve_register_quantity
        grant,packet=self._open(ref)
        result=_resolve_register_quantity(grant,packet,field,unit)
        if self._open(ref)[1]["semantic_sha256"]!=packet["semantic_sha256"]:
            raise PermissionError("Scoped register changed during the read")
        return result

    def deliver(self,ref):
        grant,packet=self._open(ref)
        resolution=packet["context"]["compression"].get("policy_resolution")
        if resolution and resolution["status"]!="advisory":
            return dict(status="clarification_required",policy_resolution=resolution,destination_contacted=False,
                        response=dict(status="clarification_required",content="The current policy records do not establish a unique decision."),
                        body_sha256=None,input_tokens=0,output_cap=0,token_source="no native request",cost_minor_units=0)
        comparison=packet.get("rate_comparison")
        if comparison and (comparison["status"]!="verified" or grant["rate_comparison"].get("delivery")=="facts"):
            if self._open(ref)[1]["semantic_sha256"]!=packet["semantic_sha256"]:
                raise PermissionError("Rate comparison sources changed before delivery")
            verified=comparison["status"]=="verified"
            status="verified" if verified else "clarification_required"
            message=("The registered source rates were reconciled." if verified
                     else "The current source records do not establish comparable group rates.")
            return dict(status=status,rate_comparison=comparison,destination_contacted=False,
                        response=dict(status=status,content=message,facts=comparison if verified else None),
                        body_sha256=None,input_tokens=0,output_cap=0,token_source="no native request",cost_minor_units=0)
        tokens=self.tokenize(packet["prompt"])
        require(isinstance(tokens,list) and tokens and all(type(x) is int and x>=0 for x in tokens)
                and len(tokens)+grant["output_cap"]<=grant["token_budget"],"Context exceeds the authorized token budget")
        credential=self.credential(grant["credential_ref"])
        if not isinstance(credential,str) or not credential:
            raise PermissionError("Destination credential unavailable")
        if self._open(ref)[1]["semantic_sha256"]!=packet["semantic_sha256"]:
            raise PermissionError("Context changed during tokenization")
        options=grant.get("model_options",{})
        require(isinstance(options,dict) and set(options)<=set(("seed","temperature","grammar","stop")),
                "Unapproved model options")
        require(("seed" not in options or type(options["seed"]) is int) and
                ("temperature" not in options or type(options["temperature"]) in (float,int) and 0<=options["temperature"]<=2)
                and ("grammar" not in options or isinstance(options["grammar"],str) and 0<len(options["grammar"])<=4096)
                and ("stop" not in options or isinstance(options["stop"],list) and len(options["stop"])<=16
                     and all(isinstance(s,str) and 0<len(s)<=256 for s in options["stop"])),"Invalid native model controls")
        body=canonical(dict(prompt=tokens,n_predict=grant["output_cap"],cache_prompt=False,**options))
        with closing(HTTPConnection("127.0.0.1",grant["port"],timeout=55)) as receiver:
            receiver.request("POST","/completion",body,headers={"Content-Type":"application/json","Authorization":"Bearer "+credential,
                             "X-Context-Task":grant["task"],"X-Context-Strategy":packet["context"]["compression"]["strategy"]})
            response=receiver.getresponse()
            if response.status!=200:raise PermissionError("Named context receiver refused delivery")
            raw=response.read(2**20+1)
        require(len(raw)<=2**20,"Context receipt exceeds its configured bound")
        receipt=dict(body_sha256=sha256(body).hexdigest(),input_tokens=len(tokens),output_cap=grant["output_cap"],
                     token_source="configured native tokenizer",response=json.loads(raw),cost_minor_units=None)
        if "choice_options" in grant:
            from .claim_delivery import assess_choice
            choice=receipt["response"].get("content")
            verdict=assess_choice(grant["question"],grant["choice_options"],packet["documents"],choice,
                                  rule=grant.get("claim_evidence"),as_of=grant["as_of"],known_at=grant["known_at"],
                                  required=grant.get("require_claim_evidence",False))
            if verdict["status"]!="not_applicable":
                # The source and grant must still be current after the native receiver finishes.
                if self._open(ref)[1]["semantic_sha256"]!=packet["semantic_sha256"]:
                    raise PermissionError("Claim source or authority changed before delivery")
                if receipt["response"].get("truncated") is True:
                    verdict.update(status="pending_verification",option=None,reason="truncated_generation")
                option=verdict["option"]
                symbol="ABC"[grant["choice_options"].index(option)] if option is not None else None
                receipt.update(status=verdict["status"],claim_verification=verdict,destination_contacted=True,
                               native_response_sha256=sha256(raw).hexdigest(),
                               native_response_canonical_sha256=pin(receipt["response"]),
                               response=dict(content=symbol,status=verdict["status"]))
        if resolution:
            receipt.update(policy_resolution=resolution,destination_contacted=True)
            receipt.setdefault("status","advisory")
        return receipt
