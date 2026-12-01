"""Observe a reference source through separate read-only transactions until both authorised effects exist."""
from contextlib import closing
from datetime import datetime,timezone
import json
from pathlib import Path
import sqlite3
import sys
from time import monotonic,sleep


def observe(source,destination):
    last=None
    deadline=monotonic()+360
    with destination.open("x",encoding="utf8",buffering=1) as output:
        while monotonic()<deadline:
            with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as db:
                db.execute("BEGIN")
                state=dict(order=db.execute("SELECT tenant,id,team,revision FROM work_orders ORDER BY tenant,id").fetchall(),
                     proposals=db.execute("SELECT intent,body_pin,requester FROM proposals ORDER BY rowid").fetchall(),
                     approvals=db.execute("SELECT intent,body_pin,approver FROM approvals ORDER BY rowid").fetchall(),
                     effects=db.execute("SELECT intent,body_pin,old_team,new_team,before_revision,after_revision,approver,executor "
                                        "FROM effects ORDER BY rowid").fetchall())
            if state!=last:
                output.write(json.dumps(dict(observed_at=datetime.now(timezone.utc).isoformat(),**state))+"\n")
                last=state
            if len(state["effects"])>=2:
                return
            sleep(.05)


if __name__=="__main__":observe(*(Path(arg).resolve() for arg in sys.argv[1:]))
