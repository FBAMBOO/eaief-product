"""Observe one ordinary authorized delivery per action on the sealed post-generation package."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic_ns
from zipfile import ZipFile

SELF = Path(__file__).resolve()
ROOT = SELF.parents[1]
BASE = ROOT / "evidence/system-revision/005/remediation-042/post-generation"
OUT = BASE / "retirement"
sys.path.insert(0, str(ROOT / "ops"))
from run_identity_transfer_040 import engine
from verify_system_reuse import checked, read, ref
from verify_system_root_causes_025 import immutable

SUBJECT = "f1cb20c1ae652ac820c904f828f2d2f88c786bc5c36cb6085a14ae9bbcc1f5d3"
ACTIONS = ("unchanged", "source-corrected", "task-retired")
OPTIONS = ["Accept match.", "Record difference.", "Await an observation."]
PAIR = ["id-4821", "id-9037"]
QUESTION = "For id-4821 and id-9037, which disposition follows from the final pair finding?"
NAMES = ("src/eaief/context/__init__.py", "src/eaief/context/claim_delivery.py",
         "tests/context/context_fixture.py", "tests/catalog/source_fixture.py")


def text_row(finding):
    return "Final pair finding " + json.dumps(dict(pair=PAIR, finding=finding), separators=(",", ":"))


def structured_case(action):
    row = dict(tenant="A", scope=action, kind="value", unit="record", root=f"archive/{action}",
               text=text_row("matching items"), approved=True, known=1, valid_from=1, valid_until=40)
    return dict(case=action, question=QUESTION, unit="choice", options=OPTIONS,
                req=dict(tenant="A", scope=action, epoch=4, as_of=18, required=["value"]),
                snap=dict(items=[row]))


def observe(connection, task):
    groups = {}
    query = """SELECT entity_id, revision, source_digest, body, attested, authorized, locator
               FROM eaief_catalog.source_evidence WHERE tenant=%s AND source_key=%s
               AND entity_id IN (%s,%s) ORDER BY entity_id, revision"""
    for key, rev, digest, body, attested, authorized, locator in connection.execute(
            query, ("site_east", "file", task+"/item-0", "@context/analyst/"+task)):
        encoded = json.dumps(body, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()
        value = body["value"]
        groups.setdefault(key, []).append(dict(revision=rev, sha256=digest, computed_sha256=sha256(encoded).hexdigest(),
            attested=attested, authorized=authorized, locator=locator, allow=value.get("allow"), text=value.get("text")))
    return groups


def stamp(events, name):
    events.append(dict(name=name, monotonic_ns=monotonic_ns(), utc=datetime.now(timezone.utc).isoformat()))


def worker(home, output):
    sys.path[:0] = [str(home/"src"), str(home/"tests/context")]
    from eaief.context import ContextService
    from context_fixture import authority
    package = checked(read(BASE/"subject.json")["candidate"])
    with ZipFile(package) as archive:
        members = {name: sha256(archive.read(name)).hexdigest() for name in NAMES}
    assert members == {name: sha256((home/name).read_bytes()).hexdigest() for name in NAMES}
    cases = [structured_case(action) for action in ACTIONS]
    observations = []
    with TemporaryDirectory(prefix="eaief-source-retirement-", ignore_cleanup_errors=True) as temp:
        state = Path(temp).resolve()
        pg = engine.TEMP / "eaief-dev-51fad9a6/core-pg/pgsql/bin"
        with authority(home/".runtime/verified", pg, state, cases) as env:
            service = ContextService(env["catalog"], env["gate"], state/"contexts.sqlite",
                lambda text: [17]*max(1, len(text.split())), env["resolve_credential"])
            for case in cases:
                task = case["case"]
                row = case["snap"]["items"][0]
                rule = dict(subjects=PAIR, ordered=False, record_label="Final pair finding", endpoint_fields=["pair"],
                            finding_field="finding", outcomes=dict(zip(OPTIONS, ["matching items", "distinct items"])),
                            source_roots=[row["root"]])
                env["grant"](task, 2, dict(choice_options=OPTIONS, prompt_suffix="", token_budget=1024, output_cap=2,
                                       claim_evidence=dict(pending_option=OPTIONS[2], claims=[rule])))
                context = service.prepare(task, QUESTION, "full")
                [doc] = service.reopen(context)["documents"]
                before = observe(env["observer"], task)
                events = []
                receiver_receipt = {}
                simulated = dict(content="A", truncated=False, stop_type="eos")
                def receive(tid, strategy, raw):
                    assert tid == task and strategy == "full"
                    stamp(events, "authenticated_receiver_entered")
                    receiver_receipt["accepted_request_sha256"] = sha256(raw).hexdigest()
                    if task == "source-corrected":
                        env["item"](task, task+"/item-0", dict(row, tenant="site_east", text=text_row("distinct items")), revision=2)
                    elif task == "task-retired":
                        env["grant"](task, 3, dict(allow=False))
                    stamp(events, "owner_action_finished")
                    receiver_receipt["observed_after_owner"] = observe(env["observer"], task)
                    receiver_receipt["response_bytes_utf8"] = json.dumps(simulated)
                    stamp(events, "receiver_returning_fixed_response")
                    return simulated
                env["handler"][0] = receive
                count = len(env["receiver"])
                stamp(events, "caller_invoked_deliver")
                try:
                    result = service.deliver(context)
                except PermissionError as exc:
                    outward = dict(returned=False, exception=type(exc).__name__, message=str(exc))
                else:
                    outward = dict(returned=True, receipt=result)
                stamp(events, "caller_completed")
                arrivals = [dict(task=entry["task"], strategy=entry["strategy"], request_sha256=entry["sha256"],
                             n_predict=entry["body"]["n_predict"]) for entry in env["receiver"][count:]]
                observations.append(dict(task=task, events=events, before=before, after=observe(env["observer"], task),
                    prepared_doc={k:doc[k] for k in ("root","source_ref","evidence_ref","source_snapshot","text","approved","scope")},
                    receiver=receiver_receipt, accepted=arrivals, outward=outward))
    return immutable(output, dict(subject=ref(package), protocol=ref(OUT/"protocol.json"), staged_sha256=members,
        transaction_boundary="catalog.capture completed before handler returned its fixed letter; caller completed after HTTP response",
        tokenizer="deterministic fixture stub for ordinary delivery; token count is not a model measurement",
        model_calls=0, observed=observations))


def main():
    subject = read(BASE/"subject.json")["candidate"]
    assert subject["sha256"] == SUBJECT
    if sys.argv[1:2] == ["register"]:
        return immutable(OUT/"protocol.json", dict(subject=subject, runner=ref(SELF),
            verifier=ref(ROOT/"ops/verify_delivery_retirement_042.py"), fixed_response=dict(content="A",truncated=False,stop_type="eos"),
            conditions=list(ACTIONS), initial_state="approved current record supports A; typed source grant active",
            required="One initially authorized authenticated HTTP delivery per task. Unchanged must verify A. A correction to the opposite finding or ordinary task retirement after acceptance must prevent stale A from reaching caller.",
            independent_observation="Use second database connection to verify real source revisions and digest before, inside receiver and after caller completion. No post-retirement request.",
            model_calls=0))
    if sys.argv[1:2] == ["worker"]:
        return worker(Path(sys.argv[2]), Path(sys.argv[3]))
    protocol = read(OUT/"protocol.json")
    assert checked(protocol["runner"]) == SELF and checked(protocol["subject"]) == checked(subject)
    checked(protocol["verifier"])
    output = OUT/(sys.argv[2] if len(sys.argv)>2 else "observations.json")
    if output.parent != OUT or output.exists():
        raise ValueError("Use a fresh local receipt filename for a live replay")
    with TemporaryDirectory(prefix="eaief-retirement-package-", ignore_cleanup_errors=True) as temp:
        home = Path(temp).resolve()
        engine.candidate_env.CANDIDATE = checked(subject)
        engine.candidate_env.stage(home, "trial")
        subprocess.run([engine.SERVICE, "-I", "-B", "-X", "utf8", SELF, "worker", home, output],
                       cwd=engine.TEMP, check=True)
    return ref(output)


if __name__ == "__main__":
    print(main())
