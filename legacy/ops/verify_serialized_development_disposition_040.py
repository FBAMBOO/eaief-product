"""Record the conditional development disposition using the independently scored upstream screen."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_serialized_development_040 import admission
from seal_serialized_development_040 import AREA,BASE,PANEL
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def verify():
    prerequisite=ref(BASE/"review.json");causal=read(checked(prerequisite))
    protocol=ref(AREA/"protocol.json");plan=read(checked(protocol))
    public=ref(AREA/"input-review.json");check=read(checked(public))
    assert check["protocol"]==protocol and check["commitment"]==plan["commitment"]
    assert causal["registration"]==plan["causal_protocol"] and causal["descriptor"]==plan["subject"] and causal["candidate"]==plan["candidate"]
    assert causal["eligible_for_new_development"]==all(r["passes"] for r in causal["development_screen"].values())
    addendum=ref(AREA/"scorer-parser-addendum.json");a=read(checked(addendum))
    assert a["protocol"]==protocol and a["registered_at"]<read(checked(causal["sealed"]))["finished"]
    if causal["eligible_for_new_development"]:
        assert admission()==prerequisite
        outcome=ref(AREA/"review.json");result=read(checked(outcome))
        assert result["input_parser_addendum"]==addendum and result["protocol"]==protocol and not result["package_created"]
        live=ref(AREA/"operating-system-receiver.json");os_receipt=read(checked(live));end=read(checked(result["raw_seal"]))
        assert os_receipt["start"]==end["start"] and os_receipt["subject"]==plan["subject"]
        assert any(r["before"]["ProcessId"]==r["after"]["ProcessId"]==os_receipt["receiver"]["pid"] and
                   r["started"]<=os_receipt["observed"]<=r["finished"] for r in (read(checked(pin)) for pin in end["resources"]))
        scope="PASSED_DEVELOPMENT" if result["eligible_for_candidate_consideration"] else "FAILED_DEVELOPMENT"
        physical=result["physical_requests"];opened=result["release"]
    else:
        try:admission()
        except PermissionError as exc:assert str(exc)=="Original paired causal screen did not pass"
        else:raise AssertionError("Ineligible causal screen admitted")
        assert not any(p.exists() for p in (AREA/"start.json",AREA/"native.sqlite",AREA/"end.json",AREA/"review.json",PANEL/"opened.json",PANEL/"release.json"))
        outcome=None;scope="SEALED_NOT_RUN_UPSTREAM_FAILED";physical=0;opened=None;live=None
    return immutable(AREA/"disposition.json",dict(program=ref(Path(__file__).resolve()),protocol=protocol,commitment=plan["commitment"],
        public_input_review=public,scorer_parser_addendum=addendum,causal_review=prerequisite,causal_conditions=causal["development_screen"],
        status=scope,actual_development=outcome,physical_requests=physical,operating_system_receiver=live,oracle_release=opened,package_created=False))


if __name__=="__main__":print(verify())
