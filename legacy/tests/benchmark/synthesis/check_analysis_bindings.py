"""Check complete business proof coverage against the frozen E1 shard inventory and both raw model stores."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[3]
BASE=ROOT/"evidence/isolated-development/20261130"
VERIFIED=ROOT/".runtime/verified"
READER=ROOT/"integrations/20261130/analysis-workspace/read_matrix.py"
TASKS={"T01":"W12-B01","T02":"W12-B02","T-AC-01":"W12-B07","T-AC-09":"W12-B15"}


def sha(raw):
    return sha256(raw).hexdigest()


def ro(db):
    return sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True)


def audit(path):
    inventory=VERIFIED/"E1/labs/evaluation/evidence/product_matrix/inventory.jsonl"
    expected=set()
    for line in inventory.read_bytes().splitlines():
        row=json.loads(line)
        if row["task"] in TASKS:
            key=row["task"],row["variant"],row["seed"]
            if key in expected:
                raise ValueError("Duplicated key in original inventory")
            expected.add(key)
    assert Counter(t for t,_,_ in expected)=={t:42 for t in TASKS}
    dag=VERIFIED/"plan/dispatch/dag.json"
    nodes={n["id"]:n for n in json.loads(dag.read_bytes())["nodes"]}
    assert all("task_id="+t+"," in nodes[card]["detail"]["implementation_scope"] for t,card in TASKS.items())
    cli=runpy.run_path(str(READER))["inspect"]
    observed=set()
    drafts_checked=0
    draft_dispositions={}
    with closing(ro(path/"bindings.sqlite")) as local, closing(ro(BASE/"matrix/observations.sqlite")) as orig, closing(ro(BASE/"matrix-concise/observations.sqlite")) as revised:
        for t,v,n,cmd,authority,both in local.execute("SELECT task,variant,seed,cli_stdout,authority,drafts FROM bindings"):
            key=t,v,n
            assert key in expected and key not in observed
            observed.add(key)
            output=json.loads(cmd)
            result=json.loads(authority)
            if t=="T02":
                assert next(iter(output["current"]))["citation"]["key"]=="policy-v2"
                assert {r["citation"]["key"] for r in output["history"]}=={"ssrs-v1","metric-owner"}
                assert not result["included_numerator"] and not result["included_denominator"] and result["legacy_denominator_included"] and result["legacy_fix"]=="unknown"
            else:
                assert result["relative_change_percent"]==-33.33 and result["analysis"]["causal"] is False
                assert [r[:2] for r in result["keyed_rows"]]==[["2026-10","A"],["2026-10","B"],["2026-11","A"],["2026-11","B"]]
                assert [r[2:4] for r in output["query"]["rows"]]==[[800,100],[400,100],[350,50],[450,150]]
                assert output["query"]["executed"]==1 and output["query"]["watermark"]==result["source_sha256"]
            for name,store in (("matrix",orig),("matrix-concise",revised)):
                draft=json.loads(both)[name]
                row=store.execute("SELECT request,response,observation FROM cells WHERE task=? AND variant=? AND seed=?",key).fetchone()
                assert sha(row[0])==draft["request_sha256"] and sha(row[1])==draft["response_sha256"] and sha(row[2])==draft["observation_sha256"]
                assert draft["text"]==json.loads(row[1])["content"] and draft["automatic_business_authority"] is False
                state=draft["draft_disposition"]
                draft_dispositions[state]=draft_dispositions.get(state,0)+1
                drafts_checked+=1
            # Reopen one public record from each shard with the exact key.
            if v=="baseline" and n==42:
                entry=cli(path,t,v,n,"matrix-concise")
                assert entry["key"]==dict(task=t,variant=v,seed=n) and entry["business_observation"] and entry["model_draft"]["text"]==json.loads(both)["matrix-concise"]["text"]
    assert observed==expected and drafts_checked==336
    rejections=[]
    for key in (("T03","baseline",42,"matrix"),("T01","new",42,"matrix"),("T01","baseline",45,"matrix"),("T01","baseline",42,"another")):
        try:
            cli(path,*key)
        except ValueError as exc:
            rejections.append(dict(key=key,error=str(exc)))
        else:
            raise ValueError("Unregistered evidence was incorrectly returned")
    return dict(task_cards=TASKS,source_inventory=sha(inventory.read_bytes()),dag=sha(dag.read_bytes()),observed=len(observed),
                drafts_reopened=drafts_checked,returned_to_caller=len(TASKS),denied_missing_keys=rejections,
                draft_labels=draft_dispositions,formal_scores_created=0,reader_sha256=sha(READER.read_bytes()),
                business_database_sha256=sha((path/"bindings.sqlite").read_bytes()),
                interpretation="Business CLI ran separately after model calls. Pairing by key preserves the historical ablation and seed. "
                "The business observation supplies neither a retrospective model score nor proof that a model reached this conclusion.")


if __name__=="__main__":
    folder=Path(sys.argv[1])
    result=audit(folder)
    out=folder/"key-readback.json"
    with out.open("x",encoding="utf8") as stream:json.dump(result,stream,indent=2,ensure_ascii=False)
    print(result["observed"],result["drafts_reopened"])
