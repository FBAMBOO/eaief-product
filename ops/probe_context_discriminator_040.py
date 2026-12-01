"""Reopen real 035 ContextPackages to test whether their verified metadata distinguishes business claims."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_capability_gate_037 import AREA as OLD,DESCRIPTOR,ZIP,bind_host,trial
from verify_system_original_quality_025 import load
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=trial.BASE/"remediation-040/context-metadata"
REG=AREA/"registration.json"
PUBLIC=AREA/"inputs.json"
FIELDS=("approved","kind","unit","root","scope","text","valid_from","valid_until","known")
TASKS=(("T03",42),("T-AC-03",44),("T01",43),("T06",43))
STATES=("matched","opposed","unlinked","absent")


def register():
    grade=ref(OLD/"review/overall-gate.json")
    raw=read(checked(grade))
    anchors={}
    for mode in ("fixed","free"):
        cells=load(raw["regimes"][mode]["evidence"])
        rows=[]
        meta=read(checked(read(checked(raw["registration"]))["public_metadata"]))
        for t,s in TASKS:
            for arm in ("baseline","D_full"):
                h,r,*_=cells[t,arm,s]
                rows.append(dict(id=t+"."+arm,question=meta[t]["prompt"]+" Choose the outcome consistent with this request and the scoped records.",
                                 doc={f:r["evidence"][0][f] for f in FIELDS},options=r["options"],seed=s,original=h,
                                 original_prompt=sha256(r["prompt"].encode()).hexdigest()))
        anchors[mode]=rows
    fresh={}
    for state in STATES:
        rows=[]
        for key,unit,entity,op in (("press","press reading","press-J","release for stamping"),("edition","weave edition","Cloth-M","carry the calibration")):
            text="Register observation: "+json.dumps(dict(subject=entity,operation="inspect",result="passed",unit=unit),sort_keys=True)
            if state!="absent":
                text+="\nIndependent record: "+json.dumps(dict(subject=entity if state!="unlinked" else entity+"-other",
                    operation=op,disposition="rejected" if state=="opposed" else "endorsed"),sort_keys=True)
            rows.append(dict(id=key,question=f"Which disposition is recorded for {op} on {entity}?",
                        doc=dict(approved=True,kind="value",unit="register",root="registry/card/"+key,scope="register/"+key,
                                 text=text,valid_from=1,valid_until=40,known=1),
                        options=["There is a matching endorsement.","There is a matching rejection.","Neither is established."],seed=42))
        fresh[state]=rows
    inputs=immutable(PUBLIC,dict(anchors=anchors,fresh=fresh))
    old=read(REG) if REG.exists() else {}
    return immutable(REG,dict(registered_at=old.get("registered_at",trial.stamp()),expires=old.get("expires",int(time())+7200),
        program=ref(Path(__file__).resolve()),verifier=ref(Path(__file__).with_name("verify_context_discriminator_040.py")),
        package=ref(ZIP),tokenizer_subject=ref(DESCRIPTOR),original=grade,harm_diagnosis=ref(OLD/"attribution/independent-review.json"),
        prior_038=ref(trial.BASE/"remediation-038/record-boundary/review.json"),
        prior_039=ref(trial.BASE/"remediation-039/evidence-scope/review.json"),inputs=inputs,
        admission="Only a same-package, explicit, independently verifiable structured fact may convey the business disposition. A valid read grant, a model-access gate, a revision or content hash alone is insufficient. Test matched, opposed, unlinked and absent evidence with identical outer identities. Preserve source identity and original inputs. If only the supplied source text or opaque content pins change, stop this proposal before implementation, model calls and promotion.",
        cases="16 actual fixed/free full/baseline harmed and benefited source anchors plus 8 new scope-preserving cases. No business service invocation, model inference, release or data outside the approved isolated fixture."))


def run(home):
    reg=ref(REG);spec=read(checked(reg));src=read(checked(spec["inputs"]))
    assert spec["program"]==ref(Path(__file__).resolve()) and spec["package"]==ref(ZIP)
    with ZipFile(ZIP) as z:
        for key in ("src/eaief/context/__init__.py","tests/context/context_fixture.py","src/eaief/context/choices.py"):
            assert (home/key).read_bytes()==z.read(key)
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    from context_fixture import authority
    from eaief.context import ContextService
    import eaief.context
    assert Path(eaief.context.__file__).resolve()==home/"src/eaief/context/__init__.py"
    host=bind_host(home)
    native=host(home/".runtime/verified",trial.TMP/"e3q11-llama",trial.TMP/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    groups={**src["anchors"],**src["fresh"]};proof=[]
    for group,entries in groups.items():
        cases=[dict(case=x["id"],question=x["question"],unit="choice",options=list("ABC"),
              req=dict(tenant="A",scope=x["doc"]["scope"],epoch=4,as_of=18,required=["value"]),
              snap=dict(items=[dict(x["doc"],tenant="A")])) for x in entries]
        case_file=AREA/"observations"/(group+".json")
        if case_file.exists():
            obs=read(case_file);assert obs["registration"]==reg
            proof.append(ref(case_file));continue
        with TemporaryDirectory(prefix="eaief-meta-040-",ignore_cleanup_errors=True) as tmp:
            root=Path(tmp).resolve()
            with authority(home/".runtime/verified",trial.TMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",root,cases) as env:
                service=ContextService(env["catalog"],env["gate"],root/"contexts.sqlite",native.tokenize,env["resolve_credential"])
                rows=[]
                for x in entries:
                    ident=x["id"]
                    env["grant"](ident,2,dict(choice_options=x["options"],prompt_suffix="",expires=spec["expires"],
                        model_options=dict(seed=x["seed"],temperature=0,grammar="root ::= [ABC]",stop=["\n"])))
                    start=trial.stamp()
                    handle=service.prepare(ident,x["question"],"full")
                    packet=service.reopen(handle)
                    gate=env["gate"].evaluate(ident,"G2")
                    rows.append(dict(task=ident,started=start,ended=trial.stamp(),handle=handle,context=packet["context"],
                         documents=packet["documents"],semantic=packet["semantic_sha256"],prompt_sha256=sha256(packet["prompt"].encode()).hexdigest(),
                         gate=dict(decision=gate["decision"],binding=gate["binding"],source_sha256=gate["source_sha256"]),
                         registered_business_bindings=sorted(k for k in env["grants"][ident] if k in ("native_disposition","rate_comparison"))))
                assert not env["receiver"]
                proof.append(immutable(case_file,dict(registration=reg,group=group,rows=rows,model_sends=len(env["receiver"]))))
    return immutable(AREA/"end.json",dict(registration=reg,observations=proof,finished=trial.stamp()))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:print(run(Path(sys.argv[2]).resolve()))
    else:
        print(register(),flush=True)
        if sys.argv[1:]!=["register"]:
            sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
            import candidate_env
            with TemporaryDirectory(prefix="eaief-meta-package-040-",ignore_cleanup_errors=True) as tmp:
                home=Path(tmp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
                subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),"worker",home],cwd=home,check=True)
