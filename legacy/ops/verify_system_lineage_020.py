"""Check the multi-hop source graph, observed witnesses and separate supported/counterevidence judgments."""
import json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import ROOT,OUT,ref,read,checked,connection,save,classify
from verify_system_reuse import digest

def verify():
    d=OUT.parent/"release-020/relations/run-001";reg,end=ref(d/"protocol.json"),ref(d/"execution.json");p,e=read(checked(reg)),read(checked(end));proof=ref(d/"roots/native.json");a=read(checked(proof))
    original,copy,retold=[a[k] for k in ("original","copy","retelling")];record={}
    for name,pin,body,*tail in a["source_records"]:
        assert digest(json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode())==pin
        record[name]=(pin,body)
    assert set(record)=={"file","sql","api"} and record["sql"][1]["value"]["origin"]==original and record["api"][1]["value"]["origin"]==copy
    assert [x["sha256"] for x in (original,copy,retold)]==[record[n][0] for n in ("file","sql","api")]
    witnesses={x["sha256"] for x in a["before"]["witnesses"]};assert a["before"]["roots"]==[original["sha256"]] and witnesses=={original["sha256"],copy["sha256"],retold["sha256"]}
    assert a["withdrawn"]["witnesses"]==a["withdrawn"]["roots"]==[] and not a["withdrawn"]["published"] and a["reopened_after_withdrawal"]
    positive,negative=[a["certificates"][k]["certificate"] for k in ("baseline","counter")]
    assert positive["outcome"]=="supported" and len(positive["premise_refs"])==3 and positive["scope"]["purpose"]=="analysis" and not positive["counterevidence_refs"]
    assert negative["outcome"]!="supported" and len(negative["counterevidence_refs"])>=1 and negative["method_version"]==positive["method_version"]
    assert set(a["source_tables"])==set(a["roots"])=={"work_fact","time_fact","employee_dim"}
    g={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    assert e["registered"]==reg and e["candidate"]==p["candidate"]==read(OUT/"installed-reference-020.json")["candidate"] and all(x==0 for x in e["exit_codes"].values())
    for item in [*e["raw"],*p["fixture"],p["driver"]]:checked(item)
    assert read(checked(p["prior_discrepancy"]))["witnesses_returned"]==2 and a["before"]["value"]==11
    assert len({(v["locator"],v["version"],v["entity"]) for v in a["before"]["witnesses"]})==3 and all(v["locator"].endswith(v["sha256"]) and v["version"]==1 for v in a["before"]["witnesses"])
    assert positive["parameters_ref"] and positive["procedure_ref"] and positive["applicability_condition"] and positive["producer_ref"] and positive["result_ref"] and positive["scope"]["constraints"]
    cs=read(d/"catalog/checks.json");assert len(cs)==12 and all(x["actual"]==x["expected"] for x in cs)
    ag=read(d/"aggregation/observations.json");assert len(ag)==7 and all(x["actual"]["status"]==x["expected_status"] and x["actual"]["aggregation_comparison"]==x["expected_aggregation"] for x in ag)
    assert (d/"relations.log").read_text().strip()=="47" and "Ran 4 tests" in (d/"unit.log").read_text()
    br=OUT.parent/"release-020/derivation-branches/run-001";run=ref(br/"execution.json");be=read(checked(run));bp=read(checked(be["registration"]));data=read(br/"native.json");expected_rows={"origin","first","sibling","second"}
    assert bp["registered_at"]<=be["started_at"]<=be["ended_at"] and p["registered_at"]<=e["started_at"]<=e["ended_at"]<=be["ended_at"]
    assert be["candidate"]==p["candidate"] and be["exit"]==0
    expected=(expected_rows,{"origin","sibling"},expected_rows,set(),expected_rows)
    assert len(data["observations"])==len(expected)
    for observation,wanted in zip(data["observations"],expected):
        product=observation["product"];actual={v["entity"]:v["sha256"] for v in product["witnesses"]}
        assert set(actual)==wanted and all(data["rows"][ent]["sha256"]==sha for ent,sha in actual.items())
        assert product["roots"]==([data["rows"]["origin"]["sha256"]] if wanted else []) and not product["published"]
        assert all(x[1] in expected_rows and x[2]==data["rows"][x[1]]["sha256"] for x in observation["native"])
    raw=[*e["raw"],*be["raw"],*p["fixture"],run,p["prior_discrepancy"]]
    assert all(checked(x) for x in raw)
    note="The same 018 case retaining only two witnesses returned all three independently rehashed file, SQL and API assertions on 020. Following both persisted derivation references yields one authorized root. Retiring the intermediate row removes only its descendants and restoring it recovers them; retiring the common root removes both branches. Three traceable premises, method, scope, applicability, and result support the baseline certificate. Separate counterevidence precludes that conclusion. Original 12 catalog, 47 relation, seven aggregation and four dependency-boundary checks were retained."
    classify(nodes,g,"W12-F11","PASS",note,proof)
    return save("evidence-roots-020",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=run,recalculator=ref(Path(__file__).resolve()),nodes=nodes,physical_sources=3,witnesses_returned=3,independent_roots=1,
        run_binding=dict(candidate=p["candidate"],dataset=p["fixture"][0],runner=p["driver"],raw=raw,registered_at=p["registered_at"],started_at=e["started_at"],ended_at=be["ended_at"],window_sources=[reg,end,be["registration"],run],isolation="Isolated PostgreSQL source, synthetic authority and reasoner with persisted external readback.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
