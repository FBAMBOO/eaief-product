"""Seal partial-scope candidate files and author observations. This tool never issues receipts."""
import hashlib
import json
from pathlib import Path
import sys

repo=Path(__file__).resolve().parents[2]
inputs=Path(sys.argv[1]).resolve()
peers=Path(sys.argv[2]).resolve()
core=repo/"evidence/core"
def sha(p):
    with p.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def write(p,x):p.write_bytes((json.dumps(x,ensure_ascii=False,indent=2)+"\n").encode())
def files(folder):return sorted(p for p in folder.rglob("*") if p.is_file())
design=json.loads((core/"preregistration.json").read_bytes())
dist=json.loads((core/"inventory-01/distributions.json").read_bytes())["inventories"]
spec={
"A01":(["process_boundary","worker","load","native_images"],["core314","psf-embed","host-python","pywin32-launcher","pywin32-process","pywin32-api","pywin32-event"],
       ["E3/capacity/batch.py","E1/labs/operations/capacity.py"],["boundary-06","load-03"]),
"A02":(["replay","tenants","storage_restore","pg_install"],["info314","service314","pg16"],
       ["E3/platform/postgres_trial.py","E1/labs/information/common.py","E2/storage/graph_keyed.py","E1/labs/service/code/pg_local.py","E1/labs/service/code/common.py"],
       ["postgres_trial-01","graph_keyed-02","tenants-03","restore-02"]),
"A07":(["replay","policy_roles","policy_probe"],["service314","pg16"],["E2/service/code/policy_delivery.py","E2/service/code/audit_holdout.py","E3/integration/sim_certs.py","E1/labs/service/code/policy.cedar","F11/f1/p04/run.py","F11/f1/p04/gate.py","F11/f1/p04/enrich.py","F11/f1/p04/build_profiles.py","E1/labs/service/code/pg_local.py"],
       ["roles-03","policy_delivery-02","audit_holdout-02","compare-01","prerequisites-01"]),
"A10":(["replay","sdk_read"],["service314","service312-venv","node24","node-packages"],["F11/contracts/openapi.v2.json","F11/contracts/eaief.v2.schema.json","F11/f1/p01/server.py","F11/f1/p01/test_p01.py","E2/service/code/transport.py","E2/service/code/transport.cjs","E2/service/code/task.proto","E2/service/lock/package-lock.json","E3/integration/sim_certs.py"],["transport-01","transport-py312","sdk-01"]),
"A12":(["replay","load","native_images"],["core314","service314","service312-venv","otelcol"],["E3/capacity/batch.py","E1/labs/operations/capacity.py","E2/service/code/queue_trial.py","E2/service/code/queue_worker.py","E1/labs/observability/upstream/binary.json"],["batch-01","queue_trial-01","queue_trial-py312"])
}
# Each entry gives the measurement location and limits of the direct observation.
claims={
"A01":[("P14.1","boundary-06/checks.json","Identical fixed request, high/low integrity marker, offline socket rule, actual DLL images and zero wrong-configuration starts."),
("P14.2 P14.5","boundary-06/checks.json","Durable single fixed request, restart under independent OS token and reinstall. Load ledger reconciled independently of replies."),
("P14.3 P14.4","load-03/summary.json","Predeclared 400 and 1600 arrivals/sec, two repeats per commit size, nearest-rank scheduled-to-client and commit percentiles and queue high-water. Product SLO and organization resource limits require approval.")],
"A02":[("P03.1 P03.2 P03.4 P05.1 P05.2","tenants-03/raw.jsonl","Two low roles, identical IDs, explicit-key/RLS/physical reference and invalid validity states, durable mismatched-tenant writes rejected. Replayed the paired authorized closures on PG16."),
("P03.5 P14.2 P14.5","restore-02/raw.jsonl","Separate connection after rollback and database restart verifies both authoritative epoch and audit. Reapplying a stale projection preserves withdrawal; verified new revision obtains 59."),
("P14.1 P14.3 P14.4","tenants-03/raw.jsonl","Paired durable read/write+audit times, ACL paths, ordinary access, build cost and deposited rows at 1k/100k/1M rows per tenant. Local propagation; organizational capacity and disaster SLO outside this experiment.")],
"A07":[("P01.1 P01.2 P01.3 P01.4 P01.5","policy_delivery-02/checks.json","Bounded policy protocol exercises current/signed bundle, supported transition, stale submission, rotation/rollback. REST SDK is a distinct A10 experiment, unadopted."),
("P02.1 P02.2 P02.3 P02.4 P09.1 P09.2","roles-03/observations.json","Source and egress use actual low roles; emitted bytes, read-only input, direct source relation, audit/intent and independent controller observed. Concurrent revocation/rotation in policy_delivery-02."),
("P02.5","compare-01/summary.json","Local in-process minimal and Cedar decision latency, same requests and six synthetic gold cases. Full end-to-end permits are separately observed, no enterprise SLA."),
("P04.1 P04.2 P04.3 P04.4","prerequisites-01/results.jsonl","5,479 F1 assertions include truth, cycle, missing template and fake clock budget; four decisions independently bound in roles-03 to local PEP controller, audit and received wire."),
("P09.3 P09.4 P09.6","audit_holdout-02/holdouts.json","Missing audit before send gives no bytes; failed final audit leaves unknown_effect, subsequent repeat observes existing intent without second delivery; 200 only acknowledges receipt.")],
"A10":[("P01.1 P01.2 P01.3 P01.4 P01.5","transport-01/metrics.json","All 432 load requests and 32 evolution cases per candidate run; response schema validated individually; actual physical connections in 1/8 lanes, 130 operation/outbox records. Python 3.12 comparison retained."),
("P09.1 P09.2 P09.3 P09.4 P09.6","sdk-01/requests.jsonl","POST duplicate, changed-body conflict, GET same-tenant readback, revoked same principal and current read denial; GET only returns accepted operation. Database witness verifies unique row; no external effects claimed."),
("P11.1 P11.2 P11.5 P13.2 P13.3 P13.5","sdk-01/sdk-routes.json","Client generation restricts two signed operations; legacy wire denied; GET reauthorizes after revocation. Private temporary SQLite and loopback only; enterprise identity, online deployment and unlisted versions unqualified.")],
"A12":[("P07.1 P07.2 P07.3 P07.4","queue_trial-01/metrics.json","Authority effect and audit in one transaction. Two killed delivery workers after receiver write, before local ack. Local synthetic destination retries by stable key. Independent paired fault and budget cases cross-referenced below."),
("P14.1 P14.2 P14.5","batch-01/summary.json","12,800 scheduled events included; database independent queries for audit versus effects; injected mid-batch abort has zero partial commits and exact-key retries identical. Local acknowledged effects and unknown are distinct."),
("P14.3 P14.4","batch-01/commits.jsonl.gz","Single/16 item commit on 100k objects at 1,600/s two seconds. Client-side receipt, CPU, queue and 400/s alternatives measured by X-A01. Growth/real-target RPO, RTO and prices require site credentials and owner decision.")]
}
shared=["E3/supply/evidence/licenses/coordinate-license-index.json","E3/supply/evidence/licenses/npm.json","E3/supply/evidence/vendor/bulletins.json","E3/supply/Q11-decisions-and-admission.md","E3/review/supply/independent-acceptance.md"]
cross={"A01":["evidence/core/X-A12/batch-01/summary.json"],"A02":[],"A07":["evidence/core/X-A10/transport-01/metrics.json"],"A10":["evidence/core/X-A07/audit_holdout-02/holdouts.json"],"A12":["evidence/core/X-A01/load-03/summary.json","evidence/X-A08/001/scheduler/pairs.jsonl","evidence/X-A08/001/scheduler/metrics.json","evidence/X-A08/001/p09/source-checks.jsonl","evidence/core/X-A07/audit_holdout-02/holdouts.json"]}
for key,(commands,profiles,candidate_inputs,runs) in spec.items():
    task="X-"+key;case=core/task
    dest=repo/"evidence"/task/"001";dest.mkdir(parents=True,exist_ok=False)
    conf=design["candidates"][key]
    registry={p:sha(inputs/p) for p in sorted(set(candidate_inputs+conf["sources"]+shared))}
    subject={"scope_id":conf["scope_id"],"candidate_revision":"core-local-r1","use":"isolated synthetic technical experiment on the measured Windows x64 image",
        "operation":conf["operation"],"out_of_scope":conf["out_of_scope"],"registration":None,"approvals":[],
        "preregistration":{"path":"evidence/core/preregistration.json","sha256":sha(core/"preregistration.json")},
        "frozen_baseline_coordinates":registry,"archive_digests":design["archive_sha256"],
        "source_files":{f"labs/core/{name}.py":sha(repo/f"labs/core/{name}.py") for name in commands},
        "runtime_inventories":{name:{"path":f"evidence/core/inventory-01/{name}.jsonl.gz",**dist[name]} for name in profiles},
        "direct_Q":conf["direct_Q"],"via_poc_Q":conf["via_poc_Q"],"applicable_Q":conf["proposed_G_Q"],"Q_limits":conf["Q_analysis"],
        "license_and_support":"Exact measured inventory and upstream notice digests are technical inputs. No organizational maintenance, redistribution, procurement, deployment or security-risk acceptance granted.",
        "no_distribution":True,"fallback":conf["reopen"],"alternative":conf["alternative"],"prerequisites_for_adoption":conf["scope_dependencies"]}
    write(dest/"subject.json",subject)
    manifest={}
    for r in runs:
        if not (case/r).is_dir() or not files(case/r):raise ValueError(r)
        for p in files(case/r):manifest[p.relative_to(repo).as_posix()]=sha(p)
    for r in cross[key]:
        p=(repo/r if (repo/r).is_file() else peers/r)
        manifest[r]=sha(p)
    checks=[]
    for labels,path,actual in claims[key]:
        p=case/path
        for criterion in labels.split():
            signed=next(x for x in design["criteria"] if x["id"]==criterion)
            checks.append(dict(criterion=criterion,expected=signed["criterion"],measurement=actual,raw=p.relative_to(repo).as_posix(),sha256=sha(p),review="PENDING"))
    (dest/"checks.jsonl").write_bytes("".join(json.dumps(c,ensure_ascii=False)+"\n" for c in checks).encode())
    write(dest/"manifest.json",dict(node_id=task,status="READY_FOR_INDEPENDENT_REVIEW",subject_sha256=sha(dest/"subject.json"),evidence=manifest,
        checks_sha256=sha(dest/"checks.jsonl"),upstream_receipts={},organizational_receipt=None))
    print(task,sha(dest/"subject.json"))
