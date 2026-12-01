"""Independent, loopback-only synthetic destination with its own SQLite receive ledger."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler,HTTPServer
import json
import sqlite3
import sys

with closing(sqlite3.connect(sys.argv[1])) as db, db:
    db.execute("create table receipt(trace text primary key, value integer)")
    class Sink(BaseHTTPRequestHandler):
        def do_POST(self):
            packet=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path!="/accept" or set(packet)!={"trace","value"}:
                self.send_error(400)
                return
            with db:
                db.execute("insert into receipt values(?,?)",(packet["trace"],packet["value"]))
            self.send_response(204)
            self.end_headers()
        def log_message(self,*args):
            pass
    with HTTPServer(("127.0.0.1",0),Sink) as server:
        print(server.server_port,flush=True)
        server.serve_forever()
