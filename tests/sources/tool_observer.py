"""Local read-only tool fixture with separate API, MCP stdio and CLI entry points."""
from contextlib import closing
import json
import sqlite3
import sys


def observe(database,transport):
    key="tool-"+transport
    with closing(sqlite3.connect(database)) as conn,conn:
        value=conn.execute("SELECT value FROM dataset WHERE tenant=? AND key=?",("site_east",key)).fetchone()[0]
        conn.execute("INSERT INTO observations VALUES(?,?,?,?,?,?,?,?,?,?)",
                     ("site_east","analyst",key,1,transport,"read","r-"+transport,"fixture-tool/v1","fixture-port","observed"))
    return value


if __name__=="__main__":
    db,mode=sys.argv[1:3]
    if mode=="MCP":
        request=json.load(sys.stdin)
        assert request=={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"read","arguments":{}}}
        print(json.dumps({"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":observe(db,mode)}]}}))
    elif mode=="CLI" and sys.argv[3:]==["read"]:
        print(observe(db,mode))
    else:
        raise ValueError("Unsupported fixture operation")
