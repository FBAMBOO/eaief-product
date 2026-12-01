"""Exercise the owner and QA signoff gate in memory using fictional principals and receipts."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"ops"))
from acceptance_owner import target_for,verify_signoff
from incremental_decisions import fingerprint
from project_dispatch import sha, formatted


def run():
    key,card,child="SIGN-AC00","W00-A00","SYS-DEMO"
    node=dict(role="fictional QA and owner",deps=[child],detail=dict(execution_card=card,
              baseline_acceptance="example",independent_oracle="example"))
    project=dict(binding={"case_id":"UNIT"},records={k:dict(subject_sha256=k,evidence={"review":k})
                                                       for k in (card,child)})
    project["records"]["S-SCOPE-"+card]=dict(subject_sha256="UNIT permit",evidence={"authority":"UNIT"})
    states={k:dict(receipt_digest=k) for k in (card,child)}
    target=fingerprint(target_for(key,node,project,states,"unit-dag"))
    now=datetime.now(timezone.utc).isoformat()
    owner={"authority_id":"UNIT owner","role":"UNIT role"}
    choice=dict(node_id=key,target_sha256=target,decision="APPROVE")
    form=dict(schema="eaief-ac-owner-decisions-v1",exported_at=now,decisions=[choice])
    qa=dict(node_id=key,role=node["role"],qa_disposition="TECHNICALLY_READY_FOR_ACCEPTANCE_OWNER",reviewer_id="UNIT reviewer",assessed_at=now,
            parent_subject={"sha256":card},subjects={child:{"subject":{"sha256":child}}})
    def exercise(bundle, decision, technical, principal):
        response=formatted(decision)
        submitted=formatted(dict(schema="eaief-combined-development-decisions-v1",exported_at=now,
                                 forms=[response.decode()])) if bundle else response
        source=dict(owner,authority_id=principal,binding=project["binding"],source_reference="Fictional in-memory test",
                    recorded_by="UNIT recorder",received_at=now,submitted_sha256=sha(submitted),response_sha256=sha(response))
        files=dict(submitted=submitted,provenance=formatted(source),independent_qa=formatted(technical))
        item={"subject":"test-subject","review":"test-review"}
        subject=dict(node_id=key,target_sha256=target,**{k:dict(path=k,sha256=sha(v)) for k,v in files.items()})
        files[item["subject"]]=formatted(subject)
        files[item["review"]]=formatted(dict(producer_id="UNIT recorder",reviewer_id="UNIT intake reviewer",reviewed_at=now))
        with patch("acceptance_owner.read_reference",return_value=owner):
            verify_signoff(key,node,project,states,"unit-dag",item,files)
    for bundled in (False,True):
        exercise(bundled,form,qa,owner["authority_id"])
    stale=deepcopy(form)
    stale["decisions"][0]["target_sha256"]="other"
    for decision,technical,principal in [(dict(form,decisions=[dict(choice,decision="DEFER")]),qa,owner["authority_id"]),
                                          (stale,qa,owner["authority_id"]), (form,dict(qa,subjects={}),owner["authority_id"]),
                                          (form,qa,"unrelated"),
                                          (form,dict(qa,assessed_at=(datetime.fromisoformat(now)+timedelta(seconds=1)).isoformat()),owner["authority_id"])]:
        try:
            exercise(True,decision,technical,principal)
        except ValueError:
            continue
        raise AssertionError("An unqualified fictional owner decision was accepted")
    print("2 isolated form shapes accepted and 5 incorrect inputs rejected. No enrollment.")


if __name__=="__main__":
    run()
