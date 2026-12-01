"""Exercise live policy conflict references and ambiguity routing in a sealed release."""
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import json
import shutil
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_policy_product as e
import system_evaluation_policy_blind as t
from system_evaluation_choices import ROOT, TEMP, SERVICE, MODEL, ref, read, encoded, now, candidate_env

B=e.trial.BASE
HERE=Path(__file__).resolve()
OUT=B/"policy-resolution-023"
PKG=B.parent/"release-023/candidate/EAIEF-REF.zip"


def samples():
    default=dict(id="policy-1",revision=1,site="A",role="reviewer",topic="travel",known_at=1,valid_from=1,valid_to=99,text="File the form at the local register.")
    def case(identity,docs):
        return dict(id=identity,question="Which action is supported by the current policy?",site="A",role="reviewer",topic="travel",as_of=8,
            stratum="direct",options=["Use the local register","Use the branch office","Refer to the finance team","Request clarification"],documents=docs)
    left=default;right=dict(left,text="File the form at the branch office.")
    malformed=dict(default);del malformed["site"]
    legacy=t.make_case(case("legacy",[left]))
    legacy["req"]["required"]=["value"];legacy["snap"]["items"][0]["kind"]="value"
    return [case("same-body",[left,dict(left)]),case("tie",[left,right]),case("revised",[left,dict(right,revision=2)]),
        case("distinct-identities",[left,dict(right,id="policy-2",text="Retain the confirmation in the archive.")]),
        case("no-rule",[dict(left,known_at=9),dict(right,valid_to=8)]),case("missing",[malformed]),
        case("one",[left]),case("cross-id",[left,dict(right,id="policy-2")])],legacy


def run(version=23):
    pack=PKG;out=OUT;cards,legacy=samples()
    with ZipFile(pack) as z:inventory=json.loads(z.read("inventory.json"))
    reg=dict(registered_at=now(),candidate=ref(pack),contract=ref(out/"integration-contract.json"),driver=ref(HERE),
        corpus=ref(e.NEW/"questions.json"),historic=ref(e.OUT/"result.json"),
        tests=cards,legacy=legacy,models=read(e.OUT/"protocol.json")["previous_model"],member_pins={i:inventory[i] for i in ("src/eaief/context/__init__.py","src/eaief/context/policy.py")},
        objectives="Each new boundary uses the real source registry and product. Duplicate identical bodies must preserve two authorized sources and native advisory. Equal-rank divergent bodies must materialize source-bound F11 open conflict, transmit nothing and return machine-readable abstention. New applicable revision releases an earlier conflict; stale references reject. Missing typed metadata, foreign ref and revoked authority must fail. Fresh stated epoch reauthorizes a current context. Multiple different IDs are separately observed with original witnesses. The independently released 12 cases are current-package technical regression and may be scored separately as typed business outcomes or actual native letters. Never map an abstention into a generated letter.",
        native=dict(input_plus_output=1024,output_cap=2,seed=42,temperature=.2))
    t.once(out/"protocol.json",reg)
    with TemporaryDirectory(prefix="eaief-case-policy-current-",ignore_cleanup_errors=True) as temp:
        home=Path(temp).resolve();candidate_env.CANDIDATE=pack;candidate_env.stage(home,"trial")
        shutil.copyfile(e.NEW/"questions.json",home/"questions.json")
        cmd=[SERVICE,"-I","-B","-X","utf8",HERE,"child",home,out]
        p=subprocess.run(cmd,cwd=home,capture_output=True)
        t.once(out/"process.json",dict(returncode=p.returncode,stderr=p.stderr.decode("utf-8","replace"),stdout=p.stdout.decode("utf-8","replace")))
        p.check_returncode()
    outputs=sorted((out/"rows").glob("*.json"));assert len(outputs)==21
    t.once(out/"end.json",dict(finished=now(),protocol=ref(out/"protocol.json"),raw=[ref(p) for p in outputs],controls=ref(out/"controls.json")))


def child(home,out):
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from eaief.context import ContextService
    from context_fixture import authority
    from native_model import LocalModel
    primary,legacy=samples();public=read(home/"questions.json");cases=[t.make_case(q) for q in primary+public]+[legacy]
    local=LocalModel(home/".runtime/verified",TEMP/"e3q11-llama",MODEL)
    with TemporaryDirectory(prefix="eaief-typed-policy-ra-") as tmp:
        scratch=Path(tmp)
        with authority(home/".runtime/verified",TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",scratch,cases) as env,local.server() as infer:
            api=ContextService(env["catalog"],env["gate"],scratch/"contexts.sqlite",local.tokenize,env["resolve_credential"])
            opened={};orig={}
            def measure(c,arm="default"):
                case=c["case"];q=c["question"];item=dict(id=case,arm=arm,started=now(),sends=[],question=q)
                def receiver(task,strategy,raw):
                    from hashlib import sha256
                    link=dict(task=task,strategy=strategy,sha256=sha256(raw).hexdigest(),body=json.loads(raw))
                    item["sends"].append(link);link["response"]=infer(raw);return link["response"]
                env["handler"][0]=receiver
                before=len(env["receiver"])
                try:
                    obj=api.prepare(case,q) if arm=="default" else api.prepare(case,q,"full")
                    packet=api.reopen(obj);formal=packet["context"]
                    item.update(context=obj,formal=formal,sources=packet["documents"],prompt=packet["prompt"],
                        conflicts=[api.read_policy_conflict(obj,r) for r in formal["conflict_refs"]])
                    item["delivery"]=api.deliver(obj);opened[case]=obj
                except (ValueError,PermissionError) as exc:item["error"]=type(exc).__name__+": "+str(exc)
                item.update(ended=now(),receiver_delta=len(env["receiver"])-before)
                return item
            for c in cases:
                case=c["case"];options=c["options"]
                suffix="Use only applicable policy as of the requested date. If it does not determine a unique outcome, select clarification. "+" ".join(l+") "+v for l,v in zip("ABCD",options))+" Respond with one letter."
                env["grant"](case,2,dict(prompt_suffix=suffix,model_options=t.OPTIONS,token_budget=1024,output_cap=2))
                result=measure(c);orig[case]=result
                t.once(out/"rows"/(case+".json"),result)
            tie=orig["tie"]; controls={}
            def denied(call):
                before=len(env["receiver"])
                try:call();return dict(denied=False,delta=len(env["receiver"])-before)
                except (ValueError,PermissionError) as exc:return dict(denied=True,delta=len(env["receiver"])-before,reason=type(exc).__name__+": "+str(exc))
            conflict_ref=tie["formal"]["conflict_refs"][0]
            controls["foreign_ref"]=denied(lambda:api.read_policy_conflict(opened["one"],conflict_ref))
            tie_case=next(c for c in cases if c["case"]=="tie")
            old_obj=opened["tie"]
            new_doc=dict(primary[1]["documents"][1],revision=2)
            c=t.make_case(dict(primary[1],documents=[primary[1]["documents"][0],new_doc]))
            env["item"]("tie","tie/item-2",dict(c["snap"]["items"][2],tenant="site_east"),revision=2)
            controls["stale_source_ref"]=denied(lambda:api.read_policy_conflict(old_obj,conflict_ref))
            controls["recovered"]=measure(tie_case)
            recovered=opened["tie"]
            env["grant"]("tie",3,dict(allow=False))
            controls["revoked"]=denied(lambda:api.deliver(recovered))
            env["grant"]("tie",4,dict(allow=True,prompt_suffix="Use the current sources. A) Local B) Branch C) Finance D) Clarify. Respond with one letter.",model_options=t.OPTIONS))
            controls["reauthorized"]=measure(tie_case)
            controls["legacy_explicit"]=measure(legacy,"full")
            t.once(out/"controls.json",controls)


if __name__=="__main__":
    if sys.argv[1]=="child":child(Path(sys.argv[2]),Path(sys.argv[3]))
    else:run()
