"""Three controlled independent media providing the same event contract to the product."""
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import sqlite3
from threading import Thread
from urllib.parse import parse_qs, urlparse


@contextmanager
def feeds(out):
    path=out/"native.json"
    sqlpath=out/"native.sqlite"
    token=secrets.token_urlsafe(24)
    current=[]
    requests=[]
    control={"on_read":None,"enabled":True}
    with closing(sqlite3.connect(sqlpath)) as db,db:
        db.execute("CREATE TABLE changes(cursor INTEGER PRIMARY KEY,tenant TEXT,id TEXT,version,kind TEXT,value TEXT)")
    def publish(rows):
        current[:]=rows
        path.write_text(json.dumps(rows,ensure_ascii=False),encoding="utf8")
        with closing(sqlite3.connect(sqlpath)) as db,db:
            db.execute("DELETE FROM changes")
            db.executemany("INSERT INTO changes VALUES(?,?,?,?,?,?)", [
                [row.get(k) for k in ("cursor","tenant","id","version","kind","value")] for row in rows])
    class Receiver(BaseHTTPRequestHandler):
        def do_GET(self):
            url=urlparse(self.path)
            args=parse_qs(url.query)
            authorized=self.headers.get("Authorization")==("Bearer "+token)
            tenant=args.get("tenant",[None])[0]
            try:
                after=int(args.get("after",["invalid"])[0])
            except ValueError:
                after=-1
            requests.append(dict(target=url.path,tenant=tenant,after=after,authorized=authorized))
            if not control["enabled"] or not authorized or tenant!="site_east" or url.path!="/changes" or after<0:
                self.send_response(403);self.end_headers();return
            body=json.dumps([row for row in current if row["tenant"]==tenant and row["cursor"]>after]).encode()
            if control["on_read"]:
                control["on_read"]()
            self.send_response(200)
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def log_message(self,*args):
            pass
    with ThreadingHTTPServer(("127.0.0.1",0),Receiver) as server:
        thread=Thread(target=server.serve_forever)
        thread.start()
        try:
            yield dict(json=path,sql=sqlpath,port=server.server_port,token=token,control=control),publish,requests
        finally:
            server.shutdown()
            thread.join()
