"""Run inspected archived fixtures with explicit in-memory transport/PG fixture bindings."""
import argparse
import os
from pathlib import Path
import runpy
import sys

p = argparse.ArgumentParser()
p.add_argument("inputs", type=Path)
p.add_argument("test", choices=["transport","policy_delivery","audit_holdout","queue_trial","postgres_trial","graph_keyed","batch"])
p.add_argument("out", type=Path)
a = p.parse_args()
e3,e2,e1,f1 = [a.inputs/k for k in ("E3","E2","E1","F11")]
cache = Path(os.environ["TEMP"])
pg = a.inputs.parent/"core-pg/pgsql/bin"
node = cache/"e3-node-v24.22.3"
os.environ["PATH"] = os.pathsep.join([str(node), str(pg),os.environ["PATH"]])
code = e2/"service/code"
sys.path[:0]=[str(code),str(e3/"integration")]
if a.test in ["transport","queue_trial","policy_delivery","audit_holdout"]:
    args = ["--work",cache/"eaief_e2_service","--e1",e1,"--f1",f1,"--out",a.out]
    import transport
    from sim_certs import issue
    transport.cert_set = issue
    if a.test in ["policy_delivery","audit_holdout"]:
        sys.path.insert(0,str(e1/"labs/service/code"))
        import pg_local
        spawn = pg_local.isolated_pg
        pg_local.isolated_pg = lambda _unused: spawn(pg)
    if a.test=="transport":
        sys.argv=["transport.py",*(str(v) for v in args)]
        from support import parse
        transport.main(parse())
        sys.exit(0)
    path=code/(a.test+".py")
elif a.test=="graph_keyed":
    args=["--e1",e1,"--pg",pg,"--out",a.out];path=e2/"storage/graph_keyed.py"
elif a.test=="postgres_trial":
    args=[cache/"eaief-e3-pg-1616/postgresql-16.16-2-windows-x64-binaries.zip",e1,a.out];path=e3/"platform/postgres_trial.py"
elif a.test=="batch":
    args=[e1,a.out];path=e3/"capacity/batch.py"
sys.argv=[str(path),*(str(v) for v in args)]
runpy.run_path(str(path),run_name="__main__")

