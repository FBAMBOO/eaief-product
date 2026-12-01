"""Package and exercise the exact signed analytical trace policy on the named release."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,now,read,ref,save

SOURCE=BASE/"trace-acceptance/run-002"
CASE=BASE/"cases/W12-T05/attempt-001/raw/observations.json"
PREVIOUS=BASE/"release-016/r2/candidate/EAIEF-REF.zip"
FILES=["src/eaief/audit/claims.py","src/eaief/audit/trace_policy.py"]
SERVICE=Path(gettempdir())/"e3q11a/service/python.exe"


def paths(ver):
    base=BASE/("release-"+ver)
    return base,base/"candidate/EAIEF-REF.zip"


def oracle():
    import rfc8785
    rows={r["step"]:r["observed"] for r in read(CASE)}
    fixed=[]
    for origin in read(SOURCE/"observations.json")["origin_locators"]:
        value=rows
        for ptr in origin["path"]:value=value[ptr]
        pin=sha256(rfc8785.dumps(value)).hexdigest()
        assert pin==origin["ref"]["sha256"]
        fixed.append(origin["ref"])
    return dict(tenant="site_east",task="CASE-01",id="matched-rates",profile="analytical/v1",origins=fixed)


def worker(home,out):
    sys.path.insert(0,str(home/"src"))
    import rfc8785
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from eaief.audit.claims import ClaimTraceReader,SQLiteTraceStore
    from eaief.audit.trace_policy import provision_analytical_authority,register_analytical_policy
    frozen=read(out/"policy.json");authority=read(out/"authority.json")
    key=bytes.fromhex(authority["public_key"]);signature=bytes.fromhex(authority["signature"])
    tenant,task,ident=[frozen[k] for k in ("tenant","task","id")]
    src=SOURCE/"trace.sqlite";dbfile=out/"installed-trace.sqlite";shutil.copyfile(src,dbfile)
    token=secrets.token_urlsafe(32);hashed=sha256(token.encode()).hexdigest()
    original=read(SOURCE/"observations.json")
    reader=ClaimTraceReader(SQLiteTraceStore(dbfile,token))
    checks=[]
    def check(name,actual,expected):
        checks.append(dict(check=name,actual=actual,expected=expected))
        assert actual==expected,name
    def status(fn):
        try: return dict(state="ok",result=fn())
        except (ValueError,sqlite3.IntegrityError) as err:return dict(state="rejected",reason=str(err))
    def read_claim(t=task,i=ident):
        try:return reader.read(t,i)
        except ValueError as err:return {"state":"rejected","reason":str(err)}
    with closing(sqlite3.connect(dbfile,isolation_level=None)) as db:
        def set_claim(value):
            db.execute("INSERT OR REPLACE INTO claim VALUES(?,?,?,?)",(tenant,value["task"],value["id"],rfc8785.dumps(value)))
        def add_grant(t,i):
            db.execute("INSERT INTO claim_grant VALUES(?,?,?,?,unixepoch()+600)",(tenant,t,i,hashed))
        add_grant(task,ident)
        for ref_id in frozen["origins"]:
            db.execute("INSERT INTO origin_grant VALUES(?,?,?,?,?,unixepoch()+600)",(tenant,ref_id["kind"],ref_id["id"],ref_id["revision"],hashed))
        original_claim=original["original"]
        generic=dict(original_claim,task="ordinary-activity",id="archive",
                     evidence=[r for r in original_claim["evidence"] if r["kind"] in ("source","policy","tool")])
        set_claim(generic);add_grant(generic["task"],generic["id"])
        check("existing generic caller on unmanaged archive",read_claim(generic["task"],generic["id"])["state"],"verified")
        check("historical full valid claim",read_claim(),original["authorized"])
        provision_analytical_authority(dbfile,tenant,task,key)
        provision_analytical_authority(dbfile,tenant,task,key)
        check("registered task before authority policy arrives",read_claim()["state"],"rejected")
        with ThreadPoolExecutor(3) as pool:
            futures=[pool.submit(register_analytical_policy,dbfile,frozen,signature) for _ in range(3)]
            for f in futures:f.result()
        check("same signed manifest produces exactly one binding",db.execute("SELECT count(*) FROM trace_policy").fetchone()[0],1)
        check("ordinary unscoped callers remain compatible",read_claim(generic["task"],generic["id"])["state"],"verified")
        check("complete governed historical claim",read_claim(),original["authorized"])
        follow=read(out/"conflicting-policy.json")
        check("different validly signed policy cannot replace an existing subject",status(lambda:register_analytical_policy(dbfile,follow["policy"],bytes.fromhex(follow["signature"])))["state"],"rejected")
        other=Ed25519PrivateKey.generate()
        check("registered task key cannot be exchanged",status(lambda:provision_analytical_authority(dbfile,tenant,task,other.public_key().public_bytes_raw()))["state"],"rejected")
        check("unrecognized signer cannot register a rule",status(lambda:register_analytical_policy(dbfile,frozen,other.sign(rfc8785.dumps(frozen))))["state"],"rejected")
        results=[]
        for item in original["cases"]:
            set_claim(item["input"]);observed=read_claim()
            check(item["case"],observed["state"] in item["allowed_states"],True)
            if item["case"]=="unobserved interior metric":check("unobservable token extent remains explicit",observed["internal_model_tokens"],None)
            results.append(dict(case=item["case"],former=item["actual"]["state"],observed=observed))
        # Different evidence versions for the same kind or a candidate-supplied policy cannot satisfy the trusted pin.
        for i in range(len(frozen["origins"])):
            shortened=[r for j,r in enumerate(frozen["origins"]) if j!=i]
            set_claim(dict(original_claim,evidence=shortened,profile="generic",required_origins=[]))
            check("sealed origin "+str(i)+" required",read_claim()["state"],"rejected")
        unregistered=dict(original_claim,id="pending-output")
        set_claim(unregistered);add_grant(task,unregistered["id"])
        check("new analytical result must await a signed policy",read_claim(task,unregistered["id"])["state"],"rejected")
        set_claim(original_claim)
        db.execute("UPDATE origin_grant SET expires=0 WHERE kind='policy' AND token_sha256=?",(hashed,))
        check("expired policy-source grant",read_claim(),{"state":"unknown"})
        db.execute("UPDATE origin_grant SET expires=unixepoch()+600 WHERE kind='policy' AND token_sha256=?",(hashed,))
        check("fully restored authorized origin set",read_claim(),original["authorized"])
    save(out/"checks.json",checks)
    save(out/"cases.json",results)


def install(ver):
    root,package=paths(ver)
    sys.path.insert(0,str(ROOT/"tests/reference_revision"))
    import launcher_shutdown as launcher
    class Paths:
        def __truediv__(self,name):return {"launcher-shutdown-regression":root/"installation","reference-product-012":package.parent}[name]
    launcher.RUN=Paths()
    for variant in ("registered","isolated"):launcher.run(ver,variant)


def run(ver,attempt):
    root,package=paths(ver)
    out=root/"trace"/attempt
    out.mkdir(parents=True,exist_ok=False)
    # Sign with an independent, ephemeral fixture authority; the reader only receives the public key and registered envelope.
    proc=subprocess.run([SERVICE,"-I","-B","-X","utf8",__file__,"freeze",out],cwd=ROOT,check=True)
    (out/"driver.py").write_bytes(Path(__file__).read_bytes())
    spec=dict(revision="CR-F2-005",candidate=ref(package),registered_at=now(),task="W12-A17",data_origin="SYNTHETIC",
              driver=ref(out/"driver.py"),dataset=ref(CASE),failed=ref(SOURCE/"execution.json"),cases=ref(SOURCE/"observations.json"),
              policy=ref(out/"policy.json"),authority=ref(out/"authority.json"),conflicting=ref(out/"conflicting-policy.json"),
              fixed="12 exact independently selected versioned origins, nine origin kinds; replay all 016 CASE-01 checks plus removal of each origin, governed subject without signed policy, key/manifest replacement, three concurrent identical policy installations, oldest ordinary three-kind archive, source-grant expiry and restoration. Optional unknown model data never upgrades.")
    save(out/"protocol.json",spec);registration=ref(out/"protocol.json");started=now()
    save(out/"start.json",dict(registration=registration,started_at=started))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import candidate_env
    try:
        with TemporaryDirectory(prefix="trace-seal-") as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=package;candidate_env.stage(home,"trial")
            proc=subprocess.run([SERVICE,"-I","-B","-X","utf8",__file__,"child",home,out],cwd=ROOT,capture_output=True,timeout=120)
            (out/"worker.log").write_bytes(proc.stdout+proc.stderr);proc.check_returncode()
        observed=read(out/"checks.json")
        assert len(observed)>=30 and all(x["actual"]==x["expected"] for x in observed)
        save(out/"execution.json",dict(registration=registration,candidate=ref(package),started_at=started,ended_at=now(),
             checks=len(observed),case_replays=len(read(out/"cases.json")),raw=[ref(p) for p in sorted(out.iterdir()) if p.is_file()]))
    except Exception as err:
        save(out/"failure.json",dict(registration=registration,error=str(err),ended_at=now()));raise


def freeze(out):
    import rfc8785
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key=Ed25519PrivateKey.generate();pol=oracle()
    save(out/"policy.json",pol)
    save(out/"authority.json",dict(role="synthetic trace-governance signer",public_key=key.public_key().public_bytes_raw().hex(),
                                  signature=key.sign(rfc8785.dumps(pol)).hex(),source=ref(CASE)))
    second=deepcopy(pol)
    second["origins"].remove(next(r for r in second["origins"] if r["kind"]=="context" and r["revision"]==1))
    save(out/"conflicting-policy.json",dict(policy=second,signature=key.sign(rfc8785.dumps(second)).hex()))


if __name__=="__main__":
    if sys.argv[1]=="freeze":freeze(Path(sys.argv[2]))
    elif sys.argv[1]=="child":worker(Path(sys.argv[2]).resolve(),Path(sys.argv[3]).resolve())
    elif sys.argv[1]=="install":install(sys.argv[2])
    else:run(sys.argv[1],sys.argv[2])
