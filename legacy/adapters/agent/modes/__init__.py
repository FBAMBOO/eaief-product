"""Local operation-scoped control for explicitly registered EAIEF reference sessions."""
from contextlib import closing
from hashlib import sha256
import json
import re
import sqlite3
import time
import rfc8785

from adapters.agent.reference.sdk import HostClient


SHAPES=("service","embedded","gateway","orchestration")
MODES=("agent_autonomous","eaief_controlled","hybrid")
CORE={"project":"project_context","resume":"resume_task","inspect_tool":"read_operation","handoff":"handoff_task"}
OPERATIONS={"probe","propose","cancel_proposal",*CORE}


def initialize(path):
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS routes(tenant,actor,credential,generation INTEGER,shape,mode,
          observe INTEGER NOT NULL,intercept INTEGER NOT NULL,model_destination TEXT,
          PRIMARY KEY(tenant,actor,credential,generation,shape,mode));
        CREATE TABLE IF NOT EXISTS approvals(tenant,actor,credential,generation INTEGER,shape,mode,op,resource INTEGER,
          recipient_generation INTEGER,expires INTEGER,enabled INTEGER,
          PRIMARY KEY(tenant,actor,credential,generation,shape,mode,op,resource,recipient_generation));
        CREATE TABLE IF NOT EXISTS observations(seq INTEGER PRIMARY KEY,tenant,actor,credential,generation INTEGER,
          shape,mode,op,trace,result,receipt TEXT);
        CREATE TABLE IF NOT EXISTS proposals(tenant,actor,credential,generation INTEGER,shape,mode,trace,resource INTEGER,
          body TEXT,digest,state,PRIMARY KEY(tenant,actor,credential,generation,shape,mode,trace));
        """)


def qualified_usage(native,estimated=None):
    if isinstance(native,dict):
        counts=[native.get("input_tokens"),native.get("output_tokens")]
        if all(type(v) is int and v>=0 for v in counts):
            return dict(classification="actual",input_tokens=counts[0],output_tokens=counts[1])
    if type(estimated) is int and estimated>=0:
        return dict(classification="estimated",input_tokens=estimated,output_tokens=None)
    return dict(classification="unobservable",input_tokens=None,output_tokens=None)


class ModeRouter:
    """The source administrator provisions routes and approvals; only its fixed model binding may be invoked."""
    def __init__(self,authority,host,core_port,model,*,model_destination):
        self.path=authority
        self.host=host
        self.port=core_port
        self.model=model
        self.model_destination=model_destination

    def _identity(self,token):
        with self.host.session(token) as (_,p,g,_,profile,identity):
            return p,g,profile,identity

    def _call_core(self,token,op,fields,g,**extra):
        rsp=HostClient(self.port,token).request(op,dict(generation=g,fields=fields,**extra))
        if rsp["code"]!=200:raise PermissionError("Core operation unavailable")
        return rsp["body"]

    def check_queue_read(self,token,mode,operation,args,result):
        who,g,_,identity=self._identity(token)
        if args.get("generation")!=g:raise PermissionError("Work item belongs to an old session")
        with closing(sqlite3.connect(self.path.as_uri()+"?mode=ro",uri=True)) as db:
            route=db.execute("SELECT observe,intercept,model_destination FROM routes WHERE (tenant,actor,credential,generation,shape,mode)=(?,?,?,?,?,?)",
                             (who["tenant"],who["actor"],identity,g,"orchestration",mode)).fetchone()
        if not route or not route[0] or operation in ("propose","handoff") and not route[1]:
            raise PermissionError("No current queue disclosure")
        if operation=="propose" and route[2]!=self.model_destination:
            raise PermissionError("Model destination changed")
        checkpoint=self._call_core(token,"project_context",["checkpoint_revision"],g)["projection"]["checkpoint_revision"]
        if operation=="propose" and result is not None:
            k=(who["tenant"],who["actor"],identity,g,"orchestration",mode)
            with closing(sqlite3.connect(self.path.as_uri()+"?mode=ro",uri=True)) as db:
                proposal=db.execute("SELECT resource,state FROM proposals WHERE (tenant,actor,credential,generation,shape,mode,trace)=(?,?,?,?,?,?,?)",
                                    (*k,args["trace"])).fetchone()
                if proposal!=(checkpoint,"proposed"):raise PermissionError("Current proposal unavailable")
                if mode=="eaief_controlled" and not db.execute("SELECT 1 FROM approvals WHERE (tenant,actor,credential,generation,shape,mode,op,resource,recipient_generation)=(?,?,?,?,?,?,?,?,0) AND enabled AND expires>?",
                                                               (*k,operation,checkpoint,int(time.time()))).fetchone():
                    raise PermissionError("Model release expired")
        if result is not None and operation in ("resume","project") and result.get("projection",{}).get("checkpoint_revision")!=checkpoint:
            raise PermissionError("Queued projection belongs to an earlier checkpoint")
        if result is not None and operation=="inspect_tool" and result!=self._call_core(token,CORE[operation],["operation_state"],g):
            raise PermissionError("Native operation changed")
        if operation=="handoff":
            c=self.call(token,"orchestration",mode,"probe",dict(generation=g,trace="read-queued-receipt"))
            if c["operation_levels"]["handoff"]!="C2":raise PermissionError("Handoff qualification changed")

    def _handoff(self,token,g,peer,peer_gen,checkpoint,trace):
        # Hold the same Core session transaction across both generation checks and the native receiver.
        with self.host.session(token) as (db,sender,epoch,expires,profile,identity):
            if (epoch!=g or "handoff_task" not in profile["operations"] or "checkpoint_revision" not in profile["fields"]
                    or self.host._recipient(db,sender,profile,peer)!=peer_gen):
                raise PermissionError("Delegated handoff changed")
            values=self.host._projection(sender,profile);grant=self.host.grant
            if (checkpoint!=values["checkpoint_revision"] or grant.tenant!=sender["tenant"]
                    or grant.operation_id!=profile["intent"] or grant.resource!="checkpoint-"+str(checkpoint)
                    or expires<=int(time.time())):
                raise PermissionError("Native checkpoint no longer matches")
            delivery_id=sha256(rfc8785.dumps([sender,epoch,peer,peer_gen,trace,profile["task"],grant.resource])).hexdigest()
            status=self.host.delivery.deliver(grant,delivery_id)
            db.execute("INSERT INTO host_audit(token_sha256,generation,operation,transport,outcome,at) VALUES(?,?,?,?,?,?)",
                       (identity,epoch,"handoff_task","embedded-modes",status,int(time.time())))
            if status not in ("sent","existing"):
                raise PermissionError("Independent delivery remains unresolved")
            return {"status":status,"delivery_id":delivery_id,"recipient_generation":peer_gen,"checkpoint":checkpoint}

    def call(self,token,shape,mode,op,arguments):
        if shape not in SHAPES or mode not in MODES or op not in OPERATIONS or not isinstance(arguments,dict):
            raise ValueError("Unknown route or operation")
        fields={"trace","generation"}|({"proposal"} if op=="cancel_proposal" else set())
        if (set(arguments)!=fields or type(arguments.get("generation")) is not int or
                not isinstance(arguments.get("trace"),str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",arguments["trace"])):
            raise ValueError("Invalid control message")
        p,g,profile,identity=self._identity(token)
        if g!=arguments["generation"]:raise PermissionError("Reauthenticate this generation")
        trace=arguments["trace"]
        key=(p["tenant"],p["actor"],identity,g,shape,mode)
        with closing(sqlite3.connect(self.path.as_uri()+"?mode=rw",uri=True,timeout=30)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            route=db.execute("SELECT observe,intercept,model_destination FROM routes WHERE (tenant,actor,credential,generation,shape,mode)=(?,?,?,?,?,?)",key).fetchone()
            if not route:raise PermissionError("Unregistered integration or control mode")
            observe,intercept,destination=route
            try:
                if op=="probe":
                    caps=HostClient(self.port,token).request()
                    if caps["code"]!=200:raise PermissionError("Current reference session unavailable")
                    prior={r[0] for r in db.execute("SELECT DISTINCT op FROM observations WHERE (tenant,actor,credential,generation,shape,mode)=(?,?,?,?,?,?) AND result='observed'",key)}
                    levels={}
                    for operation,native_op in CORE.items():
                        live=caps["body"]["operations"].get(native_op)=="available"
                        if operation=="handoff" and operation in prior:
                            # The embedded route has its own measured audit. Recheck its two native PEP grants.
                            grant=self.host.grant
                            with self.host.delivery.connect() as reader:
                                rows=reader.execute("""SELECT boundary,purpose,resource,revision,policy_epoch,source_epoch,audience,allowed_fields
                                    FROM pep_grant WHERE tenant=%s AND subject=%s AND enabled AND expires_at>clock_timestamp() ORDER BY boundary""",
                                    (p["tenant"],self.host.delivery.subject)).fetchall()
                            live=[list(v) for v in rows]==[[b,grant.purpose,grant.resource,grant.revision,grant.policy_epoch,
                                grant.source_epoch,a,["approved_value"]] for b,a in (("egress","SIM-model"),("source","SIM-source"))]
                            with self.host.session(token) as (conn,sender,epoch,_,profile,_):
                                try:
                                    destination_gen=self.host._recipient(conn,sender,profile,profile.get("recipient"))
                                    checkpoint=self.host._projection(sender,profile)["checkpoint_revision"]
                                    latest=db.execute("SELECT receipt FROM observations WHERE (tenant,actor,credential,generation,shape,mode)=(?,?,?,?,?,?) AND op='handoff' AND result='observed' ORDER BY seq DESC LIMIT 1",key).fetchone()
                                    fact=json.loads(latest[0]) if latest and latest[0] else {}
                                    live=live and fact.get("recipient_generation")==destination_gen and fact.get("checkpoint")==checkpoint
                                    if mode!="agent_autonomous":
                                        live=live and bool(db.execute("SELECT 1 FROM approvals WHERE (tenant,actor,credential,generation,shape,mode,op,resource,recipient_generation)=(?,?,?,?,?,?,?,?,?) AND enabled=1 AND expires>?",
                                                    (*key,"handoff",checkpoint,destination_gen,int(time.time()))).fetchone())
                                except (ValueError,PermissionError):live=False
                        levels[operation]="C2" if operation=="handoff" and live and observe and intercept and operation in prior else (
                            "C1" if live and observe and operation in prior and operation!="handoff" else "C0")
                    result={"operation_levels":levels,"generation":g,"inventory_complete":False}
                else:
                    if not observe:raise PermissionError("Current observation unavailable")
                    protected=op=="handoff" or op in ("propose","cancel_proposal") and mode=="eaief_controlled"
                    if protected and not intercept:raise PermissionError("Current registered gate unavailable")
                    if op in ("propose","handoff","cancel_proposal"):
                        checkpoint=self._call_core(token,"project_context",["checkpoint_revision"],g)["projection"]["checkpoint_revision"]
                        peer=profile.get("recipient")
                        peer_gen=0
                        if op=="handoff":
                            with self.host.session(token) as (core,who,current,_,prof,_):
                                if current!=g:raise PermissionError("Session generation changed")
                                peer_gen=self.host._recipient(core,who,prof,peer)
                        if protected and mode!="agent_autonomous":
                            decision=db.execute("SELECT 1 FROM approvals WHERE (tenant,actor,credential,generation,shape,mode,op,resource,recipient_generation)=(?,?,?,?,?,?,?,?,?) AND enabled=1 AND expires>?",
                                                (*key,op,checkpoint,peer_gen,int(time.time()))).fetchone()
                            if not decision:raise PermissionError("A separate current approval is required")
                    if op=="propose":
                        if destination!=self.model_destination or not intercept:raise PermissionError("Unregistered local model destination")
                        existing=db.execute("SELECT body,state,resource FROM proposals WHERE (tenant,actor,credential,generation,shape,mode,trace)=(?,?,?,?,?,?,?)",(*key,trace)).fetchone()
                        if existing:
                            if existing[1:]!=("proposed",checkpoint):raise PermissionError("Proposal withdrawn or checkpoint changed")
                            result=json.loads(existing[0])
                        else:
                            packet=self.model(checkpoint)
                            if not isinstance(packet.get("suggestion"),str) or len(packet["suggestion"])>480:raise ValueError("Invalid model proposal")
                            result=dict(state="proposed",checkpoint=checkpoint,suggestion=packet["suggestion"],
                                        usage=qualified_usage(packet.get("usage"),packet.get("estimated_input")))
                            raw=json.dumps(result,sort_keys=True)
                            db.execute("INSERT INTO proposals VALUES(?,?,?,?,?,?,?,?,?,?,'proposed')",
                                       (*key,trace,checkpoint,raw,sha256(raw.encode()).hexdigest()))
                    elif op=="cancel_proposal":
                        target=arguments["proposal"]
                        if not isinstance(target,str) or not db.execute("UPDATE proposals SET state='cancelled' WHERE (tenant,actor,credential,generation,shape,mode,trace)=(?,?,?,?,?,?,?) AND state='proposed'",(*key,target)).rowcount:
                            raise ValueError("No scoped live proposal")
                        result={"state":"cancelled"}
                    elif op=="handoff":
                        result=self._handoff(token,g,peer,peer_gen,checkpoint,trace)
                    else:
                        result=self._call_core(token,CORE[op],["operation_state"] if op=="inspect_tool" else ["checkpoint_revision"],g)
                if self._identity(token)[1]!=g:raise PermissionError("Session changed during operation")
            except (PermissionError,ValueError) as exc:
                db.execute("INSERT INTO observations(tenant,actor,credential,generation,shape,mode,op,trace,result) VALUES(?,?,?,?,?,?,?,?,?)",(*key,op,trace,"denied"))
                db.commit()
                raise
            db.execute("INSERT INTO observations(tenant,actor,credential,generation,shape,mode,op,trace,result,receipt) VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (*key,op,trace,"observed",json.dumps(result) if op=="handoff" else None))
            return result

