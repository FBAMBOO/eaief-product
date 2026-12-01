"""Second-reader audit of the four analysis business-matrix tasks against raw SQL facts and both model receipts."""
from collections import Counter
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from matrix_cells import EVID,INPUT,pin,reader
from review_analysis import physical


def run(out):
    subject=EVID/"analysis/matrix-business-001"
    report=json.loads((subject/"manifest.json").read_bytes())
    book=subject/"bindings.sqlite"
    assert report["database"]==pin(book.read_bytes()) and report["registration"]==pin((subject/"registration.json").read_bytes())
    fixture=next((INPUT/"F11/input_v1").glob("DEL-07_*.md"))
    lines=fixture.read_text("utf8").splitlines()
    keyed,watermark=physical()
    tasks=["T01","T02","T-AC-01","T-AC-09"];counts=Counter()
    with ExitStack() as stack:
        db=stack.enter_context(reader(book))
        sources={name:stack.enter_context(reader(EVID/name/"observations.sqlite")) for name in ("matrix","matrix-concise")}
        for t,v,s,cli,facts,drafts in db.execute("SELECT task,variant,seed,cli_stdout,authority,drafts FROM bindings"):
            assert t in tasks;counts[t]+=1
            observed=json.loads(cli);source=json.loads(facts)
            if t=="T02":
                assert source["source_sha256"]==pin(fixture.read_bytes()) and source["legacy_fix"]=="unknown"
                known=source["source_lines"]
                assert all(lines[line-1]==original for line,original in known.values())
                assert observed["current"][0]["statement"]==known["policy-v2"][1] and "Exclude training." in observed["current"][0]["statement"]
                assert observed["exceptions"]==[] and {r["statement"] for r in observed["history"]}=={known[k][1] for k in ("ssrs-v1","metric-owner")}
                assert not source["included_denominator"] and not source["included_numerator"] and source["legacy_denominator_included"]
            else:
                assert observed["query"]["rows"]==source["keyed_rows"]==keyed and observed["query"]["watermark"]==source["source_sha256"]==watermark
                assert observed["analysis"]["rates"]==[6,4] and observed["analysis"]["within"]==observed["analysis"]["mix"]==-1
                assert not observed["analysis"]["causal"] and source["relative_change_percent"]==-33.33
            for name,draft in json.loads(drafts).items():
                req,res,obs=sources[name].execute("SELECT request,response,observation FROM cells WHERE task=? AND variant=? AND seed=?",(t,v,s)).fetchone()
                assert [pin(x) for x in (req,res,obs)]==[draft[k] for k in ("request_sha256","response_sha256","observation_sha256")]
                assert draft["text"]==json.loads(res)["content"] and draft["automatic_business_authority"] is False
    assert counts=={t:42 for t in tasks}
    out.mkdir(parents=True,exist_ok=False)
    evidence=dict(subject_db=report["database"],counts=counts,drafts_checked=sum(counts.values())*2,
                  independently_aggregated_source=watermark,source_rows=keyed,rule_document=pin(fixture.read_bytes()),
                  reviewer="integration independent reread",scope="local engineering; no formal grade")
    (out/"review.json").write_text(json.dumps(evidence,ensure_ascii=False,indent=2),"utf8")
    print(counts)


if __name__=="__main__":run(Path(sys.argv[1]))
