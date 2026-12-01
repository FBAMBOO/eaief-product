"""Consumer of the frozen EAIEF v2 operations on one nominated loopback SIM service."""
from contextlib import closing
from hashlib import sha256
import http.client
import json
from pathlib import Path
import time
from urllib.parse import quote, urlencode

from jsonschema import Draft202012Validator, FormatChecker
import rfc8785


PINS={"openapi.v2.json":"77c995f88b4df5dea074d3da4565bbfea51cac74536849e1a0d5b2c457f6e1e2",
      "eaief.v2.schema.json":"7bbe5871d58556bbe292e715f7d66e6af60a1fab39b60f666261ea40bd38d6b7",
      "command_permissions.json":"c3fedc17c26806c6f786e959fd896b2940295b28470a652527ed1f8e1ae0a7b9",
      "trusted_producers.json":"91329a1832c4784b2763c2741a76971f2da1aa37954c239fa8aa2e827f89fbbd",
      "event_catalog.json":"173de40d60103de6c1818f525eee1600b2c62f415224d4137463ed264dcff03f",
      "type_registry.json":"ab565493598b3a2eb271e125baa3062007081b16f751dfcb2fbb0ebef4e6982f"}


def require(test, reason):
    if not test: raise ValueError(reason)


def decode(raw):
    def unique(pairs):
        result=dict(pairs)
        require(len(result)==len(pairs),"DUPLICATE_JSON_KEY")
        return result
    result=json.loads(raw.decode("utf8"),object_pairs_hook=unique)
    rfc8785.dumps(result)
    return result


def object_key(row):
    return row.get("operation_id",row.get("id",row.get("adapter_id",row.get("task_id"))))


class ContractClient:
    """The application supplies fresh per-operation authority and a permission-checked reference resolver.

    authorize(operation, resource_id) returns a trusted current tenant, principal, role, token, permission,
    environment and expiration timestamp. resolve_ref(ref) must bind the same caller and environment.
    """
    def __init__(self,contracts,port,*,authorize,resolve_ref):
        require(type(port) is int and 0<port<65536,"INVALID_LOOPBACK_PORT")
        inputs={}
        for name,pin in PINS.items():
            raw=(Path(contracts)/name).read_bytes()
            require(sha256(raw).hexdigest()==pin,"FROZEN_CONTRACT_MISMATCH")
            inputs[name]=json.loads(raw)
        api=inputs["openapi.v2.json"]
        self.wire=api["info"]["version"]
        self.port=port
        self.authorize=authorize
        self.resolve_ref=resolve_ref
        self.defs=inputs["eaief.v2.schema.json"]["$defs"]
        self.producers=inputs["trusted_producers.json"]
        self.events={r["type"]:r["logical_producer"] for r in inputs["event_catalog.json"]["events"]}
        self.types={(r["type_id"],r["schema_version"]):r["payload_schema"].split("/")[-1] for r in inputs["type_registry.json"]}
        self.commands={r["operation_id"]:r for r in inputs["command_permissions.json"]}
        self.routes={o["operationId"]:(method.upper(),api["servers"][0]["url"]+path,o)
                     for path,methods in api["paths"].items() for method,o in methods.items()}
        self.validators={}
        require(set(self.commands)=={k for k,(verb,_,_) in self.routes.items() if verb=="POST"},"COMMAND_MAP_MISMATCH")
        for key,rule in self.commands.items():
            _,path,op=self.routes[key]
            require(path=="/v2"+rule["path"] and op["x-required-permission"]==rule["permission"]
                    and op["x-eligible-roles"]==rule["eligible_roles"],"COMMAND_MAP_MISMATCH")

    def _typed(self,name,value):
        if name not in self.validators:
            self.validators[name]=Draft202012Validator({"$defs":self.defs,"$ref":"#/$defs/"+name},format_checker=FormatChecker())
        require(self.validators[name].is_valid(value),"INVALID_"+name)

    def _authority(self,operation,resource):
        session=self.authorize(operation,resource)
        rule=self.routes[operation][2]
        require(isinstance(session,dict) and session.get("environment")=="SIM" and type(session.get("expires")) is int
                and session["expires"]>time.time() and session.get("permission")==rule["x-required-permission"]
                and all(isinstance(session.get(k),str) and session[k] for k in ("tenant","principal","token","role"))
                and ("x-eligible-roles" not in rule or session["role"] in rule["x-eligible-roles"]),"NOT_AUTHORIZED")
        return dict(session)

    def _recheck(self,operation,resource,session):
        current=self._authority(operation,resource)
        require(all(current[k]==session[k] for k in ("tenant","principal","role","token")),"SESSION_CHANGED")
        return current

    def _refs(self, value, session):
        if isinstance(value,dict):
            if "tenant" in value:
                require(value["tenant"]==session["tenant"],"CROSS_TENANT")
            if set(value)=={"tenant","kind","id","revision"} or (value.get("kind")=="artifact" and {"locator","digest","tenant","id","revision"}<=value.keys()):
                ref={k:value[k] for k in ("tenant","kind","id","revision")}
                self._typed("Ref",ref)
                require(type(ref["revision"]) is int, "INVALID_REFERENCE_REVISION")
                record=self.resolve_ref(ref)
                require(isinstance(record,dict),"UNRESOLVED_REFERENCE")
                bound=record if "kind" in record else record.get("subject_ref",{})
                require(all(bound.get(k)==v for k,v in ref.items()) and type(bound.get("revision")) is int,"UNRESOLVED_REFERENCE")
            for child in value.values():self._refs(child,session)
        elif isinstance(value,list):
            for child in value:self._refs(child,session)

    def _record(self,name,value,session,*,requested=None,revision=None):
        self._typed(name,value)
        if name.startswith("Page_"):
            for item in value["items"]:
                self._record(name[5:],item,session)
            return
        require(value["tenant"]==session["tenant"] and value["producer_ref"] in {
                session["tenant"]+":"+module for module in self.producers[name].split("/")},"UNTRUSTED_PRODUCER")
        if requested is not None:
            require(object_key(value)==requested,"WRONG_RESOURCE")
        if revision is not None:
            require(type(value.get("revision")) is int and value["revision"]==revision,"WRONG_REVISION")
        if name=="Event":
            require(value["origin_producer_ref"]==session["tenant"]+":"+self.events[value["type"]],"WRONG_EVENT_ORIGIN")
        self._refs(value,session)

    def _stream(self,raw,session,resource,last):
        rows=[]
        previous=int(last) if last and last.isdecimal() else 0
        for block in raw.decode("utf8").replace("\r\n","\n").split("\n\n"):
            if not block.strip(): continue
            fields={}
            for line in block.splitlines():
                if line.startswith(":"):continue
                key,sep,val=line.partition(":")
                require(sep and key in ("id","event","data") and key not in fields,"UNEXPECTED_EVENT_FRAME")
                fields[key]=val.removeprefix(" ")
            if not fields:continue
            require(set(fields)=={"id","event","data"} and fields["id"].isdecimal(),"UNBOUND_EVENT")
            self._recheck("stream_task_events",resource,session)
            event=decode(fields["data"].encode())
            self._record("Event",event,session)
            require(event["task_id"]==resource and fields["event"]==event["type"] and type(event["sequence"]) is int
                    and int(fields["id"])==event["sequence"] and event["sequence"]>previous,"WRONG_EVENT_BINDING")
            self._recheck("stream_task_events",resource,session)
            rows.append(event)
            previous=event["sequence"]
        self._recheck("stream_task_events",resource,session)
        return rows

    def invoke(self,operation,*,resource_id=None,command=None,idempotency_key=None,if_match=None,query=None,last_event_id=None):
        require(isinstance(operation,str) and operation in self.routes,"UNKNOWN_OPERATION")
        verb,path,op=self.routes[operation]
        has_id="{id}" in path
        require((has_id and isinstance(resource_id,str) and resource_id and resource_id not in (".","..")
                 and not any(s in resource_id for s in ("/","\\","\x00"))) or (not has_id and resource_id is None),"INVALID_RESOURCE")
        session=self._authority(operation,resource_id)
        headers={"Authorization":"Bearer "+session["token"],"EAIEF-Contract":self.wire}
        if has_id:path=path.replace("{id}",quote(resource_id,safe=""))
        query={} if query is None else query
        params={p["name"]:p for p in op.get("parameters",[])}
        require(isinstance(query,dict) and set(query)<={k for k,p in params.items() if p["in"]=="query"},"UNKNOWN_QUERY")
        for key,val in query.items():
            require(Draft202012Validator(params[key]["schema"]).is_valid(val) and
                    not (params[key]["schema"].get("type")=="integer" and type(val) is not int),"INVALID_QUERY")
        if query:path+="?"+urlencode(query)
        body=None
        if verb=="POST":
            self._typed("Cmd_"+operation,command)
            if operation=="propose_information":
                schema=self.types.get((command["type"],command["type_version"]))
                require(schema,"UNREGISTERED_TYPE")
                self._typed(schema,command["content"])
            self._refs(command,session)
            require(isinstance(idempotency_key,str) and 0<len(idempotency_key)<=256,"IDEMPOTENCY_REQUIRED")
            require(("If-Match" in params)==(if_match is not None),"IF_MATCH_BINDING")
            if if_match is not None:
                require(isinstance(if_match,str) and if_match,"INVALID_IF_MATCH")
                headers["If-Match"]=if_match
            body=rfc8785.dumps(command)
            headers.update({"Idempotency-Key":idempotency_key,"Content-Type":"application/json"})
        else:
            require(command is None and idempotency_key is None and if_match is None,"READ_ONLY")
        if last_event_id is not None:
            require("Last-Event-ID" in params and isinstance(last_event_id,str) and last_event_id.isdecimal(),"INVALID_CURSOR")
            headers["Last-Event-ID"]=last_event_id
        with closing(http.client.HTTPConnection("127.0.0.1",self.port,timeout=5)) as net:
            net.request(verb,path,body,headers)
            with net.getresponse() as reply:
                status=reply.status
                media=reply.headers.get_content_type()
                content=op["responses"].get(str(status),{}).get("content",{})
                if status>=400 and media=="application/json" and "application/problem+json" in content:
                    media="application/problem+json"
                require(media in content,"UNDECLARED_RESPONSE")
                raw=reply.read(8*1024*1024+1)
                require(len(raw)<=8*1024*1024,"REPLY_TOO_LARGE")
                current=self._recheck(operation,resource_id,session)
                if media=="text/event-stream":
                    return status,self._stream(raw,current,resource_id,last_event_id)
                value=decode(raw)
                name=content[media]["schema"]["$ref"].split("/")[-1]
                if name=="Problem":
                    self._typed(name,value)
                    require(value["status"]==status,"WRONG_PROBLEM_STATUS")
                else:
                    self._record(name,value,current,requested=resource_id if verb=="GET" else None,revision=query.get("revision"))
                    if name.startswith("Page_"):
                        require("limit" not in query or len(value["items"])<=query["limit"],"WRONG_PAGE_LIMIT")
                        for item in value["items"]:
                            self._recheck(operation,object_key(item),current)
                            if "task_id" in query:
                                require(item.get("task_id")==query["task_id"],"TASK_ASSOCIATION_UNVERIFIED")
                    if name=="Operation":
                        expected="/v2/operations/"+quote(value["operation_id"],safe="")
                        require(value["status_url"]==expected and reply.getheader("Location",expected)==expected,"WRONG_OPERATION_LOCATION")
                        if verb=="POST" and self.routes[operation][1].startswith("/v2/tasks/{id}/"):
                            require(value["task_id"]==resource_id,"WRONG_TASK")
                self._recheck(operation,resource_id,current)
                return status,value
