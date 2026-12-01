"""Run the fixed pilot and verify the transitive origins from its two actual CLI readbacks."""
from hashlib import sha256
import json

from assess_reference_admission import read, ref, write
from paired_service_011 import request_ready, run_f3 as retained_run


def native_digest(value):
    raw=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    return sha256(raw).hexdigest()


def run_f3(auth,out,request,cluster,candidate,meta,local,facts,bindings,rearm,pg_state,metric,rules,catalog,fixture,analysis,archive,cli):
    retained_run(auth,out,request,cluster,candidate,meta,local,facts,bindings,rearm,pg_state,metric,rules,catalog,fixture,analysis,archive,cli)
    case=out/"f3"
    receipt=read(case/"independent-process-reads.json")
    details=[]
    for item in receipt["fresh_read_only_processes"]:
        file=case/("reopened-"+item["operation"]+".json")
        assert ref(file)==item["returned"]
        record=read(file)
        assert record["schema"]==2 and record["metric_origin_mode"]=="native"
        origins=record["context_origins"]
        native=origins["semantic"]
        semantic=native_digest(native)
        assert semantic==record["proposal"]["context_pin"]==record["context"]["compression"]["semantic_sha256"]
        assert native_digest(origins["snapshot"])==native["compact"]["snapshot"]
        assert native_digest(origins["grant"]["body"])==native["authority"]["grant_sha256"]
        assert native["authority"]["gate_sha256"]==record["context"]["gate_ref"]["id"]
        assert len(origins["origins"])==len(record["documents"])==5
        for doc in record["documents"]:
            source=origins["origins"][doc["source_ref"]["id"]]
            assert native_digest(source["body"])==doc["source_sha256"]
            assert source["snapshot"]["sha256"]==doc["source_snapshot"]
        assert set(record["metric_origins"])==set(record["metric"]["roots"])
        for pin,origin in record["metric_origins"].items():
            assert native_digest(origin["body"])==pin
        versions=[]
        for origin in [origins["grant"],*origins["origins"].values(),*record["metric_origins"].values()]:
            vector=dict(origin["snapshot"])
            pin=vector.pop("sha256")
            assert native_digest(dict(vector,versions=origin["versions"]))==pin
            versions.append(pin)
        details.append(dict(operation=item["operation"],receipt=item["sha256"],true_plan=record["plan_digest"],
                            native_context_semantic=semantic,grant_row=native["authority"]["grant_sha256"],
                            metric_origin_count=len(record["metric_origins"]),readback_source=ref(file),version_vectors=versions))
    assert len(details)==2
    readback=write(case/"native-origin-readbacks.json",dict(cluster=cluster,candidate=candidate,source=ref(case/"independent-process-reads.json"),
          method="Verification of the two actual read-only CLI replies inside the source lifetime. ContextService native JSON canonicalization and source-row hash; no extra product invocation.",details=details))
    subject=read(case/"RUN-F3.json")
    subject["evidence"]["native-origin-readbacks.json"]=readback
    subject["original_f3_observations"]=ref(case/"RUN-F3.json")
    write(case/"RUN-F3-fully-reopened.json",subject)
