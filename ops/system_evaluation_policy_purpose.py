"""Exercise ordinary and explicit decision purposes through the same scoped product."""
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import shutil
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_policy_resolution as prior
from system_evaluation_choices import ROOT,TEMP,SERVICE,MODEL,read,ref,now,candidate_env
from system_evaluation_policy_blind import once, make_case, OPTIONS
B=prior.B
PKG=B.parent/"release-024/candidate/EAIEF-REF.zip"
OUT=B/"policy-purpose-024"
HERE=Path(__file__).resolve()
DECISION="single_policy_decision"


def register():
    doc=dict(registered_at=now(),candidate=ref(PKG),contract=ref(OUT/"integration-contract.json"),driver=ref(HERE),prior_driver=ref(Path(prior.__file__).resolve()),
        model=read(prior.OUT/"protocol.json")["models"],text_cases=ref(prior.e.NEW/"questions.json"),earlier_oracle=ref(prior.e.NEW/"answers.json"),
        evaluation="All 12 disclosed cases separately on current F11 authorized analysis and single_policy_decision, plus direct routing tests for source/caller boundaries. Native letters counted on actual calls only. Programmatic clarification scored only against independently declared no rule/conflicting public applicable sources, with no invented option. Preserve all cases. Hash both source grant and gate purpose at each call; mismatched/withdrawn/stale must send zero. Bytes/tokens of native shared scope compared to the measured 023 route for matching input.",
        routing="No grammar inference or comparison of option strings. The source grant and upstream ProfileGate must both name single_policy_decision. Other purposes preserve genuine native coverage including complementary authorized policy citation.")
    once(OUT/"protocol.json",doc)


def parent():
    register()
    with TemporaryDirectory(prefix="eaief-purpose024-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=PKG;candidate_env.stage(home,"trial")
        shutil.copyfile(prior.e.NEW/"questions.json",home/"questions.json")
        p=subprocess.run([SERVICE,"-I","-B","-X","utf8",HERE,"child",home],cwd=home,capture_output=True)
        once(OUT/"process.json",dict(returncode=p.returncode,stderr=p.stderr.decode("utf-8","replace"),stdout=p.stdout.decode("utf-8","replace")))
        p.check_returncode()
    files=sorted((OUT/"rows").glob("*"))
    assert len(files)==34
    once(OUT/"end.json",dict(finished=now(),protocol=ref(OUT/"protocol.json"),rows=[ref(p) for p in files],controls=ref(OUT/"controls.json")))


def child(home):
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from eaief.context import ContextService
    from context_fixture import authority
    from native_model import LocalModel
    qs=read(home/"questions.json")
    examples={q["id"]:q for q in prior.samples()[0]}
    extra=[examples[x] for x in ["one","no-rule","tie","distinct-identities","cross-id"]]
    extra[0]=dict(extra[0],documents=[extra[0]["documents"][0],dict(extra[0]["documents"][0],id="policy-20")])
    cases=[make_case(q) for q in qs+extra]
    local=LocalModel(home/".runtime/verified",TEMP/"e3q11-llama",MODEL)
    with TemporaryDirectory(prefix="eaief-gatedecision-") as tmp:
        scratch=Path(tmp)
        with authority(home/".runtime/verified",TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",scratch,cases) as env,local.server() as infer:
            import gate as frozen
            import run as frozen_defs
            from eaief.gates.profiles import encoded
            api=ContextService(env["catalog"],env["gate"],scratch/"contexts.sqlite",local.tokenize,env["resolve_credential"])
            def upstream(c,rev,purpose):
                task=c["case"]
                b=frozen.Binding(tenant="site_east",subject="analyst",task=task,stage="G2",scope=c["req"]["scope"],
                    epoch=str(c["req"]["epoch"]),snapshot="source-snapshot/"+task,purpose=purpose,revision=rev)
                setup=frozen_defs.fixture(["CAP-02"],"G2",dict.fromkeys(frozen.DIMENSIONS,3),b)
                spec={k:v for k,v in setup.items() if k not in ("registry","binding")}|{"binding":asdict(b)}
                cur=env["gate_db"].execute("UPDATE task_specs SET serial=?,document=? WHERE tenant=? AND subject=? AND task=? AND stage=?",
                    (rev,encoded(spec),b.tenant,b.subject,task,b.stage))
                assert cur.rowcount==1
            def measure(c):
                task=c["case"];item=dict(id=task,question=c["question"],started=now(),native=[])
                before=len(env["receiver"])
                def receive(task,strategy,raw):
                    link=dict(task=task,strategy=strategy,sha256=sha256(raw).hexdigest(),body=json.loads(raw))
                    item["native"].append(link);link["response"]=infer(raw);return link["response"]
                env["handler"][0]=receive
                try:
                    obj=api.prepare(task,c["question"]);packet=api.reopen(obj);item["context"]=obj
                    item["formal"]=packet["context"];item["sources"]=packet["documents"];item["prompt"]=packet["prompt"]
                    item["gate"]=env["gate"].evaluate(task,"G2")
                    item["delivery"]=api.deliver(obj)
                except (ValueError,PermissionError) as exc:item["error"]=type(exc).__name__+": "+str(exc)
                item.update(finished=now(),receiver_delta=len(env["receiver"])-before)
                return item
            controls={}
            for c in cases:
                key=c["case"];suffix="Use only applicable policy as of the requested date. If it does not determine a unique outcome, select clarification. "+" ".join(l+") "+o for l,o in zip("ABCD",c["options"]))+" Respond with one letter."
                for mode,rev in [("analysis",2),(DECISION,3)]:
                    grants=dict(purpose=mode,prompt_suffix=suffix,model_options=OPTIONS,token_budget=1024,output_cap=2)
                    env["grant"](key,rev,grants)
                    if mode==DECISION:
                        if key=="cross-id":controls["mismatched"]=measure(c)
                        upstream(c,rev,mode)
                    result=measure(c);once(OUT/"rows"/(key+"-"+mode+".json"),result)
                    if key=="cross-id" and mode=="analysis":old=result["context"]
                if key=="cross-id":
                    def check_ref(obj):
                        before=len(env["receiver"])
                        try:api.deliver(obj);denied=False
                        except (ValueError,PermissionError):denied=True
                        return dict(denied=denied,receiver_delta=len(env["receiver"])-before)
                    controls["stale_analysis"]=check_ref(old)
                    env["grant"](key,4,dict(allow=False));controls["revoked"]=check_ref(result["context"])
                    env["grant"](key,5,dict(grants,allow=True));controls["recovered"]=measure(c)
            once(OUT/"controls.json",controls)


if __name__=="__main__":
    if sys.argv[1]=="child":child(Path(sys.argv[2]))
    else:parent()
