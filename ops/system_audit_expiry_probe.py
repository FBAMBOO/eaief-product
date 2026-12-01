"""Exercise the running 020 audit and inventory its native lifecycle operations before remediation."""
from datetime import datetime,timezone
import json,os,secrets,subprocess,sys
from pathlib import Path
from tempfile import gettempdir,TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,ref,read,save,now
from system_trace_release import paths,SERVICE
OUT,PKG=paths("020")
SELF=Path(__file__).resolve()

def worker(home,out):
    sys.path[:0]=[str(home/"src"),str(home/".runtime/verified/E1/labs/service/code")]
    from pg_local import isolated_pg
    from psycopg import sql
    from eaief.audit import AuditPort
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    import rfc8785,importlib.util
    pg=Path(gettempdir()).resolve()/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    key=Ed25519PrivateKey.generate();receipts={}
    class Sink:
        def lookup(self,t,e):return receipts.get((t,e))
        def put(self,r):receipts[r["tenant"],r["event_id"]]=key.sign(rfc8785.dumps(r))
    with isolated_pg(pg) as connect,connect() as admin:
        for f in ("storage/001_tenant_revision.sql","audit/001_transactional_events.sql"):
            admin.execute((home/"src/eaief"/f).read_text("utf8"))
        args={}
        for role,group in (("sim_a","eaief_store_client"),("local_dispatch","eaief_audit_dispatch")):
            pwd=secrets.token_urlsafe(24);args[role]=(admin.info.port,"postgres",role,pwd)
            admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {} IN ROLE {}").format(sql.Identifier(role),sql.Literal(pwd),sql.Identifier(group)))
        admin.execute("INSERT INTO eaief_store.tenant_source VALUES ('sim_a','sim-source',true)")
        admin.execute("INSERT INTO eaief_audit.worker_tenant VALUES ('local_dispatch','sim_a')")
        port=AuditPort(*args["sim_a"]);dig=port.record("expired-synthetic","sim-source",{"sample":"local original"})
        status=AuditPort(*args["local_dispatch"],receiver=Sink(),receipt_key=key.public_key()).deliver("expired-synthetic")
        native=admin.execute("SELECT m.tenant,m.event_id,m.body,m.digest,o.state FROM eaief_audit.marker m JOIN eaief_audit.outbox o USING(tenant,event_id)").fetchall()
        columns=admin.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='eaief_audit' AND table_name='marker' ORDER BY ordinal_position").fetchall()
        routines=admin.execute("SELECT routine_name FROM information_schema.routines WHERE routine_schema='eaief_audit' ORDER BY routine_name").fetchall()
        module=importlib.util.find_spec("eaief.audit.retention")
        assert len(receipts)==1 and status=="acknowledged" and native[0][3]==dig
        save(out/"native.json",dict(public_operations=sorted(n for n in vars(AuditPort) if not n.startswith("_")),native=native,
            retention_module_present=module is not None,columns=columns,public_schema_routines=routines,receiver_count=len(receipts),
            expected="Policy-bound support for keeping raw content prior to expiry, deleting it after expiry, and retaining receipt digest/history.",
            result="NOT_IMPLEMENTED" if not module and not hasattr(port,"purge") and ("expires_at",) not in columns else "REVIEW"))
def run():
    out=OUT/"audit-expiry/run-001";out.mkdir(parents=True)
    save(out/"protocol.json",dict(candidate=ref(PKG),driver=ref(SELF),registered_at=now(),task="W12-F32",fixture="one scheduled-expired synthetic audit record and signed sink receipt",criterion="Native audit exposes and enforces a scoped retention/deletion policy; retain a minimal auditable digest/receipt across disposal. Inspect actual authority tables and public operations."))
    start=now();sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory() as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=PKG;candidate_env.stage(home,"trial")
        longtmp=str(Path(gettempdir()).resolve())
        p=subprocess.run([SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,out],cwd=ROOT,capture_output=True,env={**os.environ,"TEMP":longtmp,"TMP":longtmp},timeout=180)
        (out/"run.log").write_bytes(p.stdout+p.stderr)
    save(out/"execution.json",dict(candidate=ref(PKG),registration=ref(out/"protocol.json"),started_at=start,ended_at=now(),exit=p.returncode,raw=[ref(k) for k in sorted(out.iterdir()) if k.is_file()]))
    assert not p.returncode and read(out/"native.json")["result"]=="NOT_IMPLEMENTED"
if __name__=="__main__":
    if sys.argv[1:]:worker(*map(Path,sys.argv[2:]))
    else:run()

