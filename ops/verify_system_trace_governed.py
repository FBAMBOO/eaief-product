"""Read back the signed 017 governed trace, physical origins and actual packaging boundary."""
from pathlib import Path
import sys,zipfile
import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import OUT,read,ref,checked,connection,finish
from verify_system_reuse import digest

def verify():
    d=OUT.parent/"release-017/trace/run-001";reg,end=ref(d/"protocol.json"),ref(d/"execution.json")
    p,e=read(checked(reg)),read(checked(end));assert p["candidate"]==e["candidate"] and e["registration"]==reg
    policy=read(checked(p["policy"]));authority=read(checked(p["authority"]));key=bytes.fromhex(authority["public_key"]);sig=bytes.fromhex(authority["signature"])
    verifier=Ed25519PublicKey.from_public_bytes(key);verifier.verify(sig,rfc8785.dumps(policy))
    conflict=read(checked(p["conflicting"]));verifier.verify(bytes.fromhex(conflict["signature"]),rfc8785.dumps(conflict["policy"]));assert conflict["policy"]!=policy
    sources=read(checked(p["cases"]));dataset={r["step"]:r["observed"] for r in read(checked(p["dataset"]))}
    assert policy["origins"]==[x["ref"] for x in sources["origin_locators"]] and len(policy["origins"])==12
    assert {r["kind"] for r in policy["origins"]}=={"source","evidence","contract","policy","plan","tool","artifact","context","validation"}
    identity=policy["tenant"],policy["task"],policy["id"]
    with connection(d/"installed-trace.sqlite") as db:
        assert db.execute("select tenant,task,public_key from trace_authority").fetchall()==[(*identity[:2],key)]
        assert db.execute("select tenant,task,id,document,signature from trace_policy").fetchall()==[(*identity,rfc8785.dumps(policy),sig)]
        for route in sources["origin_locators"]:
            item=route["ref"];path=route["path"];value=dataset[path[0]]
            for i in path[1:]:value=value[i]
            body=db.execute("select body from origin where tenant=? and kind=? and id=? and revision=? and producer=?",tuple(item[k] for k in ("tenant","kind","id","revision","producer"))).fetchone()[0]
            assert body==rfc8785.dumps(value) and digest(body)==item["sha256"]
    alltests=read(d/"checks.json");scores={c["check"]:c["actual"] for c in alltests};assert len(scores)==34 and all(c["actual"]==c["expected"] for c in alltests)
    assert all(scores["sealed origin "+str(i)+" required"]=="rejected" for i in range(12))
    assert scores["same signed manifest produces exactly one binding"]==1 and scores["expired policy-source grant"]=={"state":"unknown"}
    complete=scores["complete governed historical claim"];assert scores["fully restored authorized origin set"]==complete and complete["origins"]==policy["origins"] and complete["internal_model_tokens"] is None
    runs=read(d/"cases.json");assert len(runs)==9 and all(r["observed"]["state"]==("verified" if r["case"]=="unobserved interior metric" else "rejected") for r in runs)
    with zipfile.ZipFile(checked(p["candidate"])) as z:
        py={n:z.read(n) for n in z.namelist() if n.endswith(".py")}
    code=py["src/eaief/audit/trace_policy.py"];reader=py["src/eaief/audit/claims.py"]
    assert b"check_analytical_policy(self.db,tenant,task,claim_id,claim)" in reader and b"if not row:return" in code
    assert {k for k,v in py.items() if b"provision_analytical_authority" in v or b"register_analytical_policy" in v}=={"src/eaief/audit/trace_policy.py"}
    good="The enrolled managed reference task bound nine origin classes and all twelve actual source byte digests under an independent Ed25519 key; removing any required reference or issuing a different source version was rejected. Revocation and restored grants produced unknown/verified as expected."
    gap="017 covers an explicitly provisioned analytical task. No packaged normal producer or install caller provisioned that authority for new analytical tasks. Unmanaged archives and unsigned unregistered tasks continue to use generic read semantics."
    rows=[("SYS-T-AC17-"+k,"PASS",good,ref(d/"checks.json")) for k in ("P","N","R")]
    rows.extend((k,"PARTIAL",gap,ref(d/"checks.json")) for k in ["W12-A17","SIGN-AC17"])
    return finish("trace-managed-017",__file__,reg,end,rows,p["dataset"],e["raw"]+[p["cases"],p["dataset"]],e["started_at"],e["ended_at"],[reg,ref(d/"start.json"),end],"Synthetic task explicitly provisioned in isolated 017 archive with independent key.",code_review=dict(governance=gap,policy_module=digest(code),read_module=digest(reader)))
if __name__=="__main__":print(verify())
