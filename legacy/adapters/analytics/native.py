"""Native query worker. Only administrator-configured source paths and the pinned SQL are accepted."""
from contextlib import closing, contextmanager
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import sqlite3
import sys
from time import monotonic
from threading import Timer

PINS = {"E1/labs/integration/common.py":"7a4cff63521a279ee6139777e51d1671ca05ec71630fd9452d2e86876ed060c8",
        "E1/labs/integration/p08.py":"09a1eb847231939598dcd9fa64a69a8697566dd5fd2db545d4a41c38a637a36b",
        "F11/input_v1/pilot/query_sqlite.sql":"cbbc967e088a758e90f2bb73c2a433a9da160daebef37931ea11528a997674a4"}


def query(req):
    inputs=Path(req["inputs"])
    if sys.version_info[:3]!=(3,14,10) or version("duckdb")!="1.4.2" or version("sqlglot")!="28.0.0":
        raise ValueError("Runtime package lock")
    for name,want in PINS.items():
        if sha256((inputs/name).read_bytes()).hexdigest()!=want:
            raise ValueError("Changed signed query component")
    sys.path.insert(0,str(inputs/"E1/labs/integration"))
    import p08
    import duckdb
    scope=p08.Request(role=req["role"],cutoff=req["cutoff"],months=tuple(req["months"]))
    if not p08.permitted(scope):
        raise PermissionError("Source query not permitted")
    path=Path(req["database"])
    dialect=req["dialect"]
    if not path.is_file() or dialect not in ("sqlite","duckdb"):
        raise ValueError("Unavailable source or dialect")
    template=(inputs/"F11/input_v1/pilot/query_sqlite.sql").read_text("utf8")
    sql=p08.compile_sql(template,dialect,"template")
    args=dict(m1=req["months"][0],m2=req["months"][1],cutoff=req["cutoff"])
    deadline=monotonic()+req["timeout_ms"]/1000
    @contextmanager
    def connect():
        if dialect=="sqlite":
            conn=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)
            conn.set_progress_handler(lambda: int(monotonic()>=deadline),100)
        else:
            conn=duckdb.connect(str(path),read_only=True,config={"enable_external_access":"false"})
        with closing(conn):
            timer=Timer(max(0,deadline-monotonic()),conn.interrupt)
            timer.start()
            try:yield conn
            finally:
                timer.cancel()
                timer.join()
    def read_snapshot(db):
        snapshot={}
        for table,definition in p08.TABLES.items():
            columns=[v.split()[0] for v in definition.split(",")]
            shape=[r[1] for r in db.execute("PRAGMA table_info('"+table+"')").fetchall()]
            if shape!=columns:
                raise ValueError("Unqualified table shape")
            snapshot[table]=db.execute("SELECT * FROM "+table+" ORDER BY rowid").fetchall()
        pin=sha256(json.dumps(snapshot,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
        return snapshot,pin
    executed=0
    try:
        with connect() as db:
            db.execute("BEGIN")
            snapshot,observed=read_snapshot(db)
            if observed!=req["watermark"]:
                raise ValueError("Physical source watermark mismatch")
            expected=p08.oracle(snapshot,req["cutoff"])
            p08.guard(db,req["cutoff"])
            if monotonic()>=deadline:raise ValueError("Read deadline exceeded")
            executed=1
            rows=db.execute(sql,args).fetchmany(req["max_rows"]+1)
            if len(rows)>req["max_rows"]:
                raise ValueError("Output exceeds plan row limit")
            if list(map(list,rows))!=expected:
                raise ValueError("Source key reconciliation failed")
        with connect() as fresh:
            fresh.execute("BEGIN")
            if read_snapshot(fresh)[1]!=req["watermark"] or monotonic()>=deadline:
                raise ValueError("Source changed or read deadline exceeded")
        return dict(status="ok",executed=executed,rows=rows,watermark=req["watermark"],parameters=args,
                    sql_sha256=sha256(sql.encode()).hexdigest(),columns=["month","team","units","hours","productivity"])
    except (TypeError,ValueError,sqlite3.DatabaseError,duckdb.Error) as exc:
        return dict(status="gap",reason=str(exc),executed=executed,rows=[])


if __name__=="__main__":
    print(json.dumps(query(json.load(sys.stdin)),allow_nan=False))
