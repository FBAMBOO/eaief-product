"""Replay an inconclusive assessment and its corrected successor in a fictional project."""
from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ops"))
import project_dispatch as dispatch
import f4_permits


def main():
    api = dispatch.frozen()[0]
    binding = dict(case_id="UNIT", target_id="sample", target_version="v1")
    nodes = {key: dict(id=key, kind=kind, level="F0", deps=deps, scope_id=None, detail={})
             for key,kind,deps in [("X-QA","experiment",[]), ("CHECK-QA","assessment",["X-QA"]),
                                   ("W99-T01","implementation",["CHECK-QA"]), ("W99-T02","implementation",[])]}
    with TemporaryDirectory() as folder:
        root = dispatch.ROOT = Path(folder).resolve()
        dispatch.CASE = root / "evidence" / "admission" / "project-development"
        dest = dispatch.DEST = dispatch.CASE / "dispatch"
        dispatch.frozen = lambda: (api, nodes, list(nodes), None, {})
        def store(name,raw):
            path = dest / name
            path.parent.mkdir(parents=True,exist_ok=True)
            if path.is_file():
                assert raw == path.read_bytes()
            else:
                path.write_bytes(raw)
            return dict(path=name,sha256=dispatch.sha(raw))
        def project():
            with redirect_stdout(StringIO()):
                dispatch.apply_additions(dict(binding=binding,records={}),api,nodes,list(nodes),store,emit=True)
            ptr = json.loads((dest/"current.json").read_bytes())
            return tuple(json.loads((dest/ptr[k]["path"]).read_bytes()) for k in ("registry","dispatch"))
        stamp=datetime.now(timezone.utc).isoformat()
        def materials(key,label,status,reason=None):
            sub="evidence/"+label+"-subject.json"
            rev="evidence/"+label+"-review.json"
            document=dict(node_id=key,status=status,test_run=label,producer_id="qa engineer")
            if reason:
                document["items"]=[dict(status="INCONCLUSIVE",limits=reason)]
            raw=dispatch.formatted(document)
            (root/sub).write_bytes(raw)
            (root/rev).write_bytes(dispatch.formatted(dict(node_id=key,subject_path=sub,subject_sha256=dispatch.sha(raw),
                producer_id="qa engineer",reviewer_id="qa reviewer",status=status,reason=reason,reviewed_at=stamp)))
            return key, sub, rev, []
        def reject(args):
            try:
                dispatch.queue_card(*args)
            except ValueError:
                return
            raise AssertionError("Invalid submission was queued")
        store("additions/empty.json",dispatch.formatted(dict(binding=binding,received_at=stamp,technical=[])))
        project()
        dispatch.queue_card(*materials("X-QA","input","ACCEPTED"))
        project()
        reject(materials("CHECK-QA","missing-reason","INCONCLUSIVE"))
        blocked=materials("CHECK-QA","partial","INCONCLUSIVE","QA withheld external sample")
        dispatch.queue_card(*blocked)
        registry,report=project()
        assert registry["records"]["CHECK-QA"]["status"] == "INCONCLUSIVE"
        assert report["ready"] == ["W99-T02"] and report["project_status_counts"]["BLOCKED"] == 1
        assert project()==(registry,report)
        reject(blocked)
        dispatch.queue_card(*materials("CHECK-QA","new-evidence","ACCEPTED"))
        fresh, report=project()
        assert fresh["records"]["CHECK-QA"]["status"]=="ACCEPTED" and report["ready"]==["W99-T01","W99-T02"]
        dispatch.queue_card(*materials("W99-T01","failed","REWORK","Measured value missed threshold"))
        failed, report=project()
        assert failed["records"]["W99-T01"]["status"]=="REWORK" and "W99-T01" in report["ready"]
        dispatch.queue_card(*materials("W99-T01","bounded-fix","INCONCLUSIVE","External blind sample missing"))
        held, report=project()
        assert held["records"]["W99-T01"]["status"]=="INCONCLUSIVE" and report["ready"]==["W99-T02"]
        assert len(list((dest/"additional-work").glob("*/raw.zip")))==5
        # The candidate pins a material build that the signed permission node does not itself depend on.
        permission="S-UNIT-PERMIT"
        nodes[permission]=dict(id=permission,kind="signature",level="F4_TEST_PERMISSION",deps=[],scope_id="QA-ONLY",detail={})
        permitted=dict(decision="APPROVE",target_sha256="f"*64,target=dict(product_subjects={"W99-T01":"QA build"}))
        store("permit-inputs/fixture.json",b"{}")
        observed=[]
        def collect(m,api,entry,key,nodes,states,records,binding,writer,now,pins):
            observed.append(pins.get("W99-T01"))
        with patch.object(f4_permits,"load_inputs",return_value=({permission:(stamp,permitted)},{"qa-sample":"v1"})), \
             patch.object(f4_permits,"window_state",return_value="ACTIVE"),patch.object(f4_permits,"register",side_effect=collect):
            project()
            assert observed[-1] is None
            dispatch.queue_card(*materials("W99-T01","validated","ACCEPTED"))
            accepted,report=project()
            assert observed[-1]==accepted["records"]["W99-T01"]["subject_sha256"]
            fix="evidence/upstream-finding.json"
            raw=dispatch.formatted(dict(counterexample="The QA source receipt was withdrawn"))
            (root/fix).write_bytes(raw)
            store("corrections/upstream.json",dispatch.formatted(dict(schema="eaief-project-technical-withdrawal-v1",
                binding=binding,reviewer_id="QA auditor",observed_at=stamp,reason="fixture source withdrawn",
                evidence=dict(path=fix,sha256=dispatch.sha(raw)),affected={"X-QA":accepted["records"]["X-QA"]["subject_sha256"]})))
            project()
            assert observed[-1] is None
        print("PASS: real planner preserved assessment reason and raw evidence, blocked child, advanced unrelated and reassessed new evidence.")


if __name__=="__main__":
    main()
