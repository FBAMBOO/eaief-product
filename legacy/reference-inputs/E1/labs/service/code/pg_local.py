"""Fresh localhost-only PostgreSQL with ephemeral SCRAM credentials; refuse existing clusters."""
from contextlib import contextmanager
from pathlib import Path
import secrets
import csv
import subprocess
import tempfile
import psycopg

from common import port

@contextmanager
def isolated_pg(bindir):
    with tempfile.TemporaryDirectory(prefix="eaief-f2-pg-") as work:
        root = Path(work)
        # initdb starts a restricted Windows token. Give the current user's SID an explicit
        # inheritable ACE on this new private directory (tempfile otherwise grants OWNER RIGHTS).
        sid=list(csv.reader(subprocess.check_output(["whoami","/user","/fo","csv","/nh"],text=True).splitlines()))[0][1]
        subprocess.run(["icacls",str(root),"/grant",f"*{sid}:(OI)(CI)(F)"],check=True,stdout=subprocess.DEVNULL)
        cluster = root/"data"
        assert not cluster.exists()
        secret = secrets.token_urlsafe(36)
        pwfile = root/"init.pw"
        pwfile.write_text(secret,encoding="ascii")
        def run(exe,*argv):
            with (root/"utility.log").open("wb") as log:
                r=subprocess.run([str(bindir/(exe+".exe")),*map(str,argv)],stdout=log,stderr=log,timeout=60)
            if r.returncode:
                raise RuntimeError(exe+" failed: "+(root/"utility.log").read_bytes().decode(errors="replace")[-1024:])
        run("initdb","-D",cluster,"--auth=scram-sha-256","--username=sim_admin","--pwfile",pwfile,
            "--encoding=UTF8","--locale=C")
        pwfile.unlink()
        p=port()
        run("pg_ctl","-D",cluster,"-l",root/"pg.log","-o",f"-h 127.0.0.1 -p {p}","-w","start")
        def connect(user="sim_admin", password=None, db="postgres"):
            return psycopg.connect(host="127.0.0.1",port=p,dbname=db,user=user,
                                   password=secret if password is None else password,connect_timeout=4,autocommit=True)
        try:
            yield connect
        finally:
            run("pg_ctl","-D",cluster,"-m","fast","-w","stop")
