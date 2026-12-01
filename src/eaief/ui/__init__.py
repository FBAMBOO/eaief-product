"""Current-session local workspace: bounded projections over independently registered domain views."""
import base64
import csv
from hashlib import sha256
import hmac
from io import StringIO
import json
from pathlib import Path
import re
import secrets
from threading import Lock
from time import time
from urllib.parse import parse_qs,urlsplit


class Stale(ValueError):pass
class Partial(RuntimeError):pass


def encoded(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


def one(obj,k,default=""):
    value=obj.get(k,[default])
    if len(value)!=1:raise ValueError("Duplicate filter")
    return value[0]


def read_body(handler):
    n=int(handler.headers.get("Content-Length","0"))
    if not 0<n<=65536:raise ValueError("Request too large")
    def unique(items):
        val=dict(items)
        if len(val)!=len(items):raise ValueError("Duplicate field")
        return val
    obj=json.loads(handler.rfile.read(n),object_pairs_hook=unique)
    if not isinstance(obj,dict):raise ValueError("Expected JSON object")
    return obj


class Workspace:
    def __init__(self,views):
        self.views=dict(views)
        for k,v in self.views.items():
            if not re.fullmatch(r"U0[1-9]",k) or v.descriptor["id"]!=k:raise ValueError("Unknown or mismatched registered view")
        self.secret=secrets.token_bytes(32)
        self.lock=Lock()
        self.tickets={}

    def ticket(self,token):
        b=secrets.token_urlsafe(32)
        with self.lock:
            self.tickets={k:v for k,v in self.tickets.items() if v[1]>time()}
            self.tickets[b]=(token,time()+90)
        return b

    def _cursor(self,binding,index):
        raw=encoded([binding,index])
        return base64.urlsafe_b64encode(hmac.digest(self.secret,raw,"sha256")+raw).decode()

    def _offset(self,token,binding):
        raw=base64.b64decode(token,altchars=b"-_",validate=True)
        if len(raw)<34 or not hmac.compare_digest(raw[:32],hmac.digest(self.secret,raw[32:],"sha256")):raise ValueError("Invalid cursor")
        key,index=json.loads(raw[32:])
        if key!=binding:raise Stale("Refresh this list")
        if type(index) is not int or index<0:raise ValueError("Invalid page")
        return index

    @staticmethod
    def _rows(view,principal):
        allowed={"id","revision","state",*view.descriptor["columns"]}
        rows=view.list(principal)
        if not isinstance(rows,list):raise RuntimeError("Domain did not return visible rows")
        safe=[]
        for row in rows:
            if (not isinstance(row,dict) or not isinstance(row.get("id"),str) or not row["id"]
                    or type(row.get("revision")) is not int or row["revision"]<1 or not isinstance(row.get("state"),str)):
                raise RuntimeError("Incomplete domain row")
            safe.append({k:v for k,v in row.items() if k in allowed})
        if len({r["id"] for r in safe})!=len(safe):raise RuntimeError("Ambiguous domain record")
        return sorted(safe,key=lambda r:r["id"])

    def handle(self,request,host):
        path=urlsplit(request.path)
        ct="application/json; charset=utf-8"
        try:
            if request.command=="GET" and re.fullmatch(r"/workspace(?:/U0[1-9])?/?",path.path):
                return 200,Path(__file__).with_name("workspace.html").read_bytes(),"text/html; charset=utf-8"
            if path.path=="/api/session" and request.command=="POST":
                data=read_body(request)
                if set(data)!={"ticket"} or not isinstance(data["ticket"],str):raise PermissionError()
                with self.lock:binding=self.tickets.pop(data["ticket"],None)
                if not binding or binding[1]<=time():raise PermissionError()
                with host.session(binding[0]):return 200,{"token":binding[0]},ct
            auth=request.headers.get("Authorization","")
            if not auth.startswith("Bearer "):raise PermissionError()
            with host.session(auth[7:]) as (_,principal,epoch,_,profile,identity):
                allowed={k:v for k,v in self.views.items() if k in profile.get("views",())}
                if path.path=="/api/workspace-ticket" and request.command=="POST":
                    if not allowed:raise PermissionError()
                    return 200,{"ticket":self.ticket(auth[7:])},ct
                if path.path=="/api/views" and request.command=="GET":
                    return 200,{"views":[v.descriptor for v in allowed.values()],"principal":principal},ct
                key=path.path.rsplit("/",1)[-1]
                if path.path!="/api/views/"+key or key not in allowed:raise PermissionError()
                view=allowed[key]
                rows=self._rows(view,principal)
                if request.command=="POST":
                    req=read_body(request)
                    if (set(req)!={"operation","record_id","revision","parameters"} or req["operation"] not in view.descriptor["actions"]
                        or type(req["revision"]) is not int or req["revision"]<0 or not isinstance(req["record_id"],str)
                        or len(req["record_id"])>256 or not isinstance(req["parameters"],dict)):
                        raise ValueError("Unknown command shape")
                    current=next((r for r in rows if r["id"]==req["record_id"]),None)
                    if (current and current["revision"]!=req["revision"]) or (not current and req["revision"]!=0):raise Stale()
                    result=view.execute(principal,req["operation"],req["record_id"],req["revision"],req["parameters"])
                    if isinstance(result,dict):
                        result={k:v for k,v in result.items() if k in {"id","revision","state","status",*view.descriptor["columns"]}}
                    return 200,{"state":"ready","result":result},ct
                if request.command!="GET":return 405,{"state":"error"},ct
                search=parse_qs(path.query,keep_blank_values=True)
                if "events_after" in search:
                    if set(search)!={"events_after"} or not hasattr(view,"events"):raise ValueError("Unsupported event stream")
                    after=int(one(search,"events_after"))
                    if after<0:raise ValueError("Invalid event position")
                    events=view.events(principal,after)
                    return 200,{"state":"ready" if events else "empty","items":events,"next_sequence":events[-1]["sequence"] if events else after},ct
                if set(search)-{"q","limit","cursor","format","since"}:raise ValueError("Unknown filter")
                q=one(search,"q").casefold().strip()
                limit=int(one(search,"limit","30"));as_format=one(search,"format","json")
                since=int(one(search,"since","0"))
                if len(q)>240 or not 1<=limit<=100 or since<0 or as_format not in ("json","csv"):raise ValueError("Invalid filter")
                rows=[r for r in rows if r["revision"]>since and (not q or q in encoded(r).decode().casefold())]
                version=sha256(encoded([identity,epoch,key,q,since,rows])).hexdigest()
                cursor=one(search,"cursor")
                offset=self._offset(cursor,version) if cursor else 0
                page=rows[offset:offset+limit]
                nxt=self._cursor(version,offset+limit) if offset+limit<len(rows) else None
                if as_format=="csv":
                    fp=StringIO(newline="")
                    cols=list(dict.fromkeys(["id","revision","state",*view.descriptor["columns"]]))
                    writer=csv.writer(fp);writer.writerow(cols)
                    for row in page:
                        fields=[]
                        for col in cols:
                            value=row.get(col,"")
                            if isinstance(value,(dict,list)):value=encoded(value).decode()
                            if isinstance(value,str) and value.lstrip().startswith(("=","@","+","-")):value="'"+value
                            fields.append(value)
                        writer.writerow(fields)
                    return 200,fp.getvalue().encode("utf-8-sig"),"text/csv; charset=utf-8"
                state="partial" if any(r.get("state")=="partial" for r in page) else "ready" if page else "empty"
                return 200,dict(state=state,items=page,next_cursor=nxt,version=version,descriptor=view.descriptor),ct
        except Stale:return 409,{"state":"stale"},ct
        except Partial:return 206,{"state":"partial","items":[]},ct
        except PermissionError:return 403,{"state":"denied"},ct
        except (ValueError,TypeError,KeyError):return 400,{"state":"error"},ct
        except (OSError,RuntimeError):return 503,{"state":"error"},ct
