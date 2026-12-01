"""Loopback metadata transport over a provisioned source-class port. The source owns read authority."""
from collections import OrderedDict, deque
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
from threading import Event, Lock, Thread
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from .scoped import Unavailable


def encode(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":")).encode()


class MetadataAccess:
    """Register versioned source descriptors and reopen native grants before every page or event."""

    def __init__(self, source, validate, descriptors, token, *, lifetime=300):
        self.source = source
        self.validate = validate
        self.by_version = {}
        for descriptor in descriptors:
            self.check_descriptor(descriptor)
            version = descriptor["contract_version"]
            if version in self.by_version:
                raise ValueError("Duplicate adapter version")
            self.by_version[version] = dict(descriptor)
        self.secret = sha256(token.encode()).digest()
        self.expires = monotonic() + lifetime
        self.cursors = OrderedDict()
        self.cache = OrderedDict()
        self.lock = Lock()
        self.audit = deque(maxlen=4096)

    def check_descriptor(self, obj):
        if not isinstance(obj,dict):
            raise ValueError("INVALID_SCHEMA")
        self.validate("SourceDescriptor",obj)
        if obj["contract_version"] not in ("1.0","2.0"):
            raise ValueError("VERSION_UNSUPPORTED")

    def live(self, token, version):
        if not secrets.compare_digest(sha256(token.encode()).digest(),self.secret) or monotonic() >= self.expires:
            raise PermissionError()
        if version not in self.by_version:
            raise ValueError("VERSION_UNSUPPORTED")
        descriptor = self.by_version[version]
        health = self.native("health")
        if (descriptor["tenant"]!=health["tenant"] or descriptor["state"]!="active" or
                str(health["epoch"])!=descriptor["acl_epoch"] or health["mode"]!="read_only"):
            raise PermissionError()
        return (health["tenant"],health["source"],health["epoch"],version)

    def native(self, operation, **kwargs):
        try:
            return self.source.call(operation,**kwargs)
        except (PermissionError,Unavailable,ValueError) as exc:
            raise PermissionError("Source unavailable") from exc

    def remember(self, store, key, value):
        with self.lock:
            store[key] = value
            store.move_to_end(key)
            if len(store)>128:
                store.popitem(last=False)

    def page(self,token,version,cursor):
        binding = self.live(token,version)
        offset = 0
        if cursor:
            with self.lock:
                stored = self.cursors.get(cursor)
            if not stored or stored[0]!=binding or monotonic()>=stored[2]:
                raise PermissionError()
            offset = stored[1]
        changes = self.native("change_feed",after=offset)
        ref = None
        if changes:
            change=changes[0]
            cache_key=(binding,change["key"],change["revision"],change["op"])
            with self.lock:
                ref=self.cache.get(cache_key)
            if ref is None:
                ref={"type":"source","tenant":binding[0],"id":change["key"],"revision":change["revision"],"event":change["op"]}
                self.remember(self.cache,cache_key,ref)
            else:
                self.audit.append({"channel":"cache","result":"live-ref-read"})
        if self.live(token,version)!=binding:
            raise PermissionError()
        if ref is None:
            return {"refs":[],"cursor":cursor}
        next_cursor=secrets.token_urlsafe(24)
        self.remember(self.cursors,next_cursor,(binding,change["seq"],min(self.expires,monotonic()+120)))
        return {"refs":[ref],"cursor":next_cursor}


@contextmanager
def serve(access, *, stream_seconds=10):
    stopping=Event()

    class LocalServer(ThreadingHTTPServer):
        daemon_threads=False

    class Handler(BaseHTTPRequestHandler):
        timeout=15
        def reply(self,code,doc):
            payload=encode(doc)
            self.send_response(code)
            self.send_header("Content-Type","application/json; charset=utf-8")
            self.send_header("Content-Length",str(len(payload)))
            self.send_header("Cache-Control","no-store")
            self.end_headers()
            self.wfile.write(payload)

        def request_metadata(self):
            request_id=secrets.token_hex(12)
            parsed=urlsplit(self.path)
            version=self.headers.get("EAIEF-Adapter-Version","")
            auth=self.headers.get("Authorization","")
            token=auth[7:] if auth.startswith("Bearer ") else ""
            try:
                binding=access.live(token,version)
                access.audit.append({"request":request_id,"channel":"source","result":"authorized","scope":binding[1]})
                if self.command=="POST" and parsed.path=="/metadata/validate":
                    length=int(self.headers.get("Content-Length",0))
                    if not 0<length<=16384:
                        raise ValueError("INVALID_SCHEMA")
                    descriptor=json.loads(self.rfile.read(length))
                    access.check_descriptor(descriptor)
                    if descriptor["contract_version"]!=version:
                        raise ValueError("VERSION_UNSUPPORTED")
                    if descriptor["tenant"]!=binding[0]:
                        raise PermissionError()
                    return self.reply(200,{"status":"valid","request":request_id})
                if self.command!="GET":
                    raise PermissionError()
                if parsed.path=="/metadata/handshake":
                    return self.reply(200,{"version":version,"scope":binding[1],"mode":"metadata_only","request":request_id})
                if parsed.path not in ("/metadata/page","/metadata/events"):
                    raise PermissionError()
                args=parse_qs(parsed.query)
                if set(args)-{"cursor"} or len(args.get("cursor",[]))>1:
                    raise ValueError("INVALID_SCHEMA")
                cursor=args.get("cursor",[None])[0]
                if parsed.path=="/metadata/page":
                    observed=access.page(token,version,cursor)
                    access.audit.append({"request":request_id,"channel":"egress","fields":len(observed["refs"])})
                    return self.reply(200,{**observed,"request":request_id})
                cursor=self.headers.get("Last-Event-ID") or cursor
                observed=access.page(token,version,cursor)
                self.send_response(200)
                self.send_header("Content-Type","text/event-stream")
                self.send_header("Cache-Control","no-store")
                self.end_headers()
                until=monotonic()+stream_seconds
                try:
                    while monotonic()<until and not stopping.is_set():
                        if observed["refs"]:
                            latest=access.page(token,version,cursor)
                            if latest["refs"]!=observed["refs"]:
                                observed=latest
                                continue
                            cursor=latest["cursor"]
                            self.wfile.write(b"id: "+cursor.encode()+b"\nevent: metadata\ndata: "+encode(observed["refs"][0])+b"\n\n")
                            self.wfile.flush()
                            access.audit.append({"request":request_id,"channel":"egress","fields":1})
                        if stopping.wait(.15):
                            break
                        observed=access.page(token,version,cursor)
                except (PermissionError,Unavailable):
                    access.audit.append({"request":request_id,"channel":"stream-end","result":"source-unavailable","fields":0})
                return
            except (PermissionError,Unavailable):
                access.audit.append({"request":request_id,"channel":"denial","fields":0})
                return self.reply(403,{"status":"unavailable"})
            except (TypeError,ValueError,KeyError,UnicodeError) as exc:
                kind="VERSION_UNSUPPORTED" if str(exc)=="VERSION_UNSUPPORTED" else "INVALID_SCHEMA"
                return self.reply(422,{"status":kind})
        def do_GET(self):
            try:
                self.request_metadata()
            except (ConnectionError,TimeoutError):
                pass
        do_POST=do_GET
        def log_message(self,*args):
            pass
    with LocalServer(("127.0.0.1",0),Handler) as server:
        thread=Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server.server_port
        finally:
            stopping.set()
            server.shutdown()
            thread.join()
