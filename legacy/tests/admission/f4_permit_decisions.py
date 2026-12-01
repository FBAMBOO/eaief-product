"""Use fictional authority, candidate and deadlines in a fresh directory; never register a live permit."""
from datetime import datetime,timedelta,timezone
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops"))
import f4_permits as permits
from f4_candidates import bind_candidate
import project_dispatch as project


def run():
    engine=project.frozen()[0]
    now=datetime.now(timezone.utc)
    stamp=lambda delta:(now+timedelta(minutes=delta)).isoformat()
    pk=permits.fingerprint
    pin=lambda data:sha256(data).hexdigest()
    form=project.formatted
    k="S-SCOPE-W12-T05"
    parent="W12-T02"
    case=dict(case_id="QA-ONLY",target_id="temporary test box",target_version="v1")
    n={"id":k,"level":"F4_TEST_PERMISSION","kind":"signature","scope_id":"SCOPE-W12-T05","deps":[parent],"detail":{"operation":"read synthetic case"}}
    states={parent:dict(status="ACCEPTED",receipt_digest="2"*64,grants={}),k:dict(status="AWAIT_AUTHORITY")}
    facts={parent:dict(status="ACCEPTED",subject_sha256="1"*64)}
    nodes={k:n,"W12-T05":dict(deps=[parent,k]),parent:dict(kind="plan")}
    row=dict(node_id=k,card_id="W12-T05",scope_id=n["scope_id"],definition_sha256="3"*64,reference="card-5",
             inputs=["fixture"],dependencies=[parent],operation="read synthetic case",independent_role="independent QA",
             enterprise_dependencies=[],status="AWAIT_AUTHORITY")
    spec=dict(case_spec=dict(id="CASE-TEST",fixture="synthetic seed",steps=[dict(run_id="s1",expected_artifact_or_state="checked")],
              negative_branches=["refused"],expected_final="replayed"),acceptance=["read-only"])
    row["permit_offer"]=bind_candidate(row,spec,nodes,states,dict(binding=case,records=facts),"4"*64)
    catalog=dict(dag_sha256="4"*64,packet_sha256="5"*64,items=[row])
    offer=row["permit_offer"]
    answer=dict(node_id=k,scope_id=n["scope_id"],definition_sha256=row["definition_sha256"],target=offer["target"],
                target_sha256=offer["target_sha256"],decision="APPROVE",window_start=stamp(-1),window_end=stamp(15))
    response=dict(schema=permits.SCHEMA,dag_sha256=catalog["dag_sha256"],packet_sha256=catalog["packet_sha256"],
                  exported_at=stamp(-4),decisions=[answer])
    source=dict(schema="eaief-f4-permit-provenance-v1",binding=case,authority_id="fictional owner",role="SIM project owner",
                source_reference="isolated controlled synthetic QA input",recorded_by="QA assembler",received_at=stamp(-3),response_sha256=pin(form(response)))
    review=dict(schema="eaief-f4-permit-review-v1",binding=case,producer_id="QA assembler",reviewer_id="separate QA reader",
                reviewed_at=stamp(-2),response_sha256=pin(form(response)),provenance_sha256=pin(form(source)),verdict="ACCEPTED",rows={k:pk(answer)})
    def denied(fn):
        try:fn()
        except (ValueError,KeyError,TypeError):return True
        return False
    passed=[]
    def check(label,condition):
        if not condition:raise AssertionError(label)
        passed.append(label)
    check("valid exact candidate",permits.validate(form(response),catalog,now=now)==response)
    for delta in (dict(target_sha256="0"*64),dict(scope_id="other"),dict(window_start=stamp(19)),dict(window_end=stamp(-2)),
                  dict(target={**offer["target"],"binding":{"case_id":"else"}}),dict(decision="OTHER")):
        check("changed "+str(next(iter(delta))),denied(lambda:permits.validate(form(dict(response,decisions=[answer|delta])),catalog,now=now)))
    check("cannot misroute preparation material",denied(lambda:permits.validate(form(dict(response,schema="eaief-test-permit-preparation-v1")),catalog,now=now)))
    check("empty decisions",denied(lambda:permits.validate(form(dict(response,decisions=[])),catalog,now=now)))
    check("duplicate decisions",denied(lambda:permits.validate(form(dict(response,decisions=[answer,answer])),catalog,now=now)))
    check("enterprise/unfinished object",denied(lambda:permits.validate(form(response),dict(catalog,items=[dict(row,permit_offer=offer|{"eligible":False})]),now=now)))
    for choice in ("RETURN","DEFER"):
        negative=dict(response,decisions=[answer|dict(decision=choice,window_start=None,window_end=None)])
        check(choice,permits.validate(form(negative),catalog,now=now)==negative)
    for change in (dict(reviewer_id=source["authority_id"]),dict(provenance_sha256="a"*64),dict(rows={}),dict(reviewed_at=stamp(-8))):
        check("attribution "+str(next(iter(change))),denied(lambda:permits.check_attribution(form(response),form(source),form(review|change),now)))
    with TemporaryDirectory() as temp:
        folder=Path(temp).resolve()
        m=SimpleNamespace(DEST=folder,ROOT=folder,sha=pin,formatted=form)
        def store(name,raw):
            path=folder/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(raw)
            return dict(path=name,sha256=pin(raw))
        authref=store("old-authority.json",form(dict(authority_id=source["authority_id"],role=source["role"])))
        reg=store("progress-"+"6"*64+".json",form(dict(binding=case,records={"S-A01":{"evidence":{"authority":authref}}})))
        store("current.json",form(dict(binding=case,registry=reg)))
        paths=[folder/name for name in ("answer.json","provenance.json","opinion.json")]
        for path,value in zip(paths,(response,source,review)):path.write_bytes(form(value))
        with patch.object(permits,"build_f4_catalog",return_value=catalog):
            entries,generations=permits.load_inputs(m,engine,submit=paths,now=now)
            duplicate,names=permits.load_inputs(m,engine,submit=paths,now=now)
            check("same triplet has one archive",generations==names and len(generations)==1 and duplicate==entries)
            records=dict(facts)
            permits.register(m,engine,entries[k],k,nodes,states,records,case,store,now,{parent:facts[parent]["subject_sha256"]})
            stored=records[k]
            status=engine["receipt"](n,stored,case,folder,{parent:states[parent]["receipt_digest"]},now,{})
            check("real frozen engine accepted exact grant",status[0]=="ACCEPTED" and len(status[3])==1)
            check("physical window retained",next(iter(status[3].values()))["window_end"]==answer["window_end"])
            for title,when,pins in (("scheduled",now-timedelta(minutes=3),{parent:"1"*64}),("expired",now+timedelta(hours=1),{parent:"1"*64}),
                                    ("changed build",now,{parent:"9"*64})):
                r=dict(facts)
                permits.register(m,engine,entries[k],k,nodes,states,r,case,store,when,pins)
                check(title,k not in r)
            archive=folder/next(iter(generations))
            archive.write_bytes(archive.read_bytes()+b" ")
            check("changed raw event rejected",denied(lambda:permits.load_inputs(m,engine,now=now)))
    print(len(passed),"isolated permit checks passed")


if __name__=="__main__":
    run()
