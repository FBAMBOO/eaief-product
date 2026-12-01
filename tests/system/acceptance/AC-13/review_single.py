"""Rerun one named AC-13 independent witness without selecting or executing its sibling cases."""
from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from review_system_cases import ROOT, digest, holdout, native, read, write
from permit_guard import finish, start


def run(node, pg, output):
    allowed={f"SYS-T-AC13-{kind}":kind for kind in ("P","N","R")}
    if node not in allowed or not output.is_relative_to(ROOT/"evidence"/node):
        raise ValueError("Select one signed SYS-T-AC13 case and a fresh directory belonging to it")
    kind=allowed[node]
    binding=start("W12-A13", witness_node=node)
    output.mkdir(parents=True,exist_ok=False)
    write(output/"guard-start.json",binding)
    module=importlib.util.spec_from_file_location("accepted_ac13_case_helpers",HERE/"run.py")
    engine=importlib.util.module_from_spec(module)
    module.loader.exec_module(engine)
    from action_cases import provision_order,rejected,timeout_after_commit
    from broker_fixture import execution_fixture
    from eaief.reconciliation import Reconciler
    inputs=ROOT/".runtime/verified"
    cluster=holdout(engine,inputs,pg,kind,output)
    extra=[]
    class Audit:
        def check(self,case,name,actual,expected):
            if case!="T-AC13-"+kind:
                raise ValueError("The independent witness selected a different system case")
            extra.append(dict(test=name,actual=actual,expected=expected))
            write(output/"additional-checks.json",extra)
            if actual!=expected:raise AssertionError(extra[-1])
    audit=Audit()
    case="T-AC13-"+kind
    if kind in {"P","N"}:
        with TemporaryDirectory(prefix="eaief-ac13-one-",ignore_cleanup_errors=True) as store, execution_fixture(inputs,pg,Path(store)) as f:
            f.update(inputs=inputs,pg=pg,workspace=Path(store),business_contracts={})
            other_cluster=str(f["admin"].execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0])
            audit.check(case,"fresh additional source cluster",other_cluster!=cluster,True)
            if kind=="P":
                timeout=timeout_after_commit(f,audit,case,"one-positive-timeout")
                q,v,a=provision_order(f,"one-positive-cut","one-positive-cut")
                observed=engine.cut(f,q,v,a,True)
                rec=Reconciler(f["client"]())
                audit.check(case,"post-commit recovery",rec.reconcile(q["tenant"],q["intent"]),"verified")
                f["admin"].execute("UPDATE eaief_exec.targets SET enabled=false WHERE tenant=%s AND id=%s",(q["tenant"],q["target"]))
                audit.check(case,"no replay after withdrawal",rejected(lambda:rec.dispatch(q["tenant"],q["intent"],v,a)),True)
                reverse=q|dict(intent="one-positive-rollback",operation="compensate",value=0,revision=8,compensates=q["intent"])
                audit.check(case,"no compensation after withdrawal",rejected(lambda:rec.compensate(
                    q["tenant"],q["intent"],reverse,f["validated"](reverse),None)),True)
                after=native(f,q)
                audit.check(case,"one source effect",[len(after["receipts"]),after["state"][2:4]],[1,[7,8]])
                detail=dict(timeout=timeout,cut=observed,after=after)
            else:
                q,v,a=provision_order(f,"one-negative-fence","one-negative-fence")
                f["admin"].execute("UPDATE eaief_exec.targets SET fence=fence+1 WHERE tenant=%s AND id=%s",(q["tenant"],q["target"]))
                audit.check(case,"old fence denied at source",f["client"]().submit(q,v,a),"denied")
                after=native(f,q)
                audit.check(case,"unchanged stale-lease target",[after["receipts"],after["state"][2:4]],[[],[0,7]])
                detail=dict(after=after)
            write(output/"additional-source.json",dict(cluster=other_cluster,observed=detail))
    signed=next(row for row in read(inputs/"plan/dispatch/dag.json")["nodes"] if row["id"]==node)
    write(output/"oracle.json",signed["detail"])
    end=finish("W12-A13",binding)
    write(output/"guard-finish.json",end)
    write(output/"manifest.json",dict(node_id=node,producer_id="Codex /root/platform",
        measured_at=datetime.now(timezone.utc).isoformat(),parent_subject_sha256=binding["independent_review"]["accepted_subject"]["sha256"],
        permit_sha256=binding["target_sha256"],script_sha256=digest(Path(__file__)),common_holdout_sha256=digest(HERE/"review_system_cases.py"),
        raw={p.name:digest(p) for p in sorted(output.glob("*.json"))}))
    print(node,digest(output/"manifest.json"))


if __name__=="__main__":
    run(sys.argv[1],Path(sys.argv[2]).resolve(),Path(sys.argv[3]).resolve())
