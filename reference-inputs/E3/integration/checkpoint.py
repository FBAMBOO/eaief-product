"""Write one synthetic frozen handoff on its own connection. Parent owns this short-lived process."""
import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing

request=json.loads(sys.stdin.buffer.readline())
with closing(sqlite3.connect(request["database"])) as db:
    with db:
        db.execute("insert or ignore into context_record values(?,?,?)",
                   (request["op"],bytes.fromhex(request["package"]),bytes.fromhex(request["wire"])))
    row=db.execute("select package,expected from context_record where op=?",(request["op"],)).fetchone()
    print(json.dumps(dict(pid=os.getpid(),op=request["op"],package=row[0].hex(),wire=row[1].hex(),
                          stored_digest=hashlib.sha256(row[0]).hexdigest())),flush=True)
    if request["fault_after_commit"]:
        # Exact cut point. The harness terminates this process after observing its durable acknowledgement.
        sys.stdin.buffer.read(1)
