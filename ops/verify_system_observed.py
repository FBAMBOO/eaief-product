"""Emit a binding to the actual original window and independently classified observations."""
from pathlib import Path
from contextlib import closing
import sqlite3
from verify_system_acceptance_common import ROOT, OUT, ref, read, checked, classify, save

def connection(path):
    return closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1",uri=True))

def finish(label, script, reg, end, assessments, data, raw, start, stop, clocks, scope, **extra):
    p=read(checked(reg))
    for item in [end, p["candidate"],data,p["driver"],*raw,*clocks]: checked(item)
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    nodes={}
    for node,status,finding,proof in assessments:
        checked(proof)
        classify(nodes,graph,node,status,finding,proof)
    return save(label,dict(revision="CR-F2-005",candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=reg,execution=end,recalculator=ref(Path(script).resolve()),nodes=nodes,
        run_binding=dict(candidate=p["candidate"],dataset=data,runner=p["driver"],raw=raw,
        registered_at=p["registered_at"],started_at=start,ended_at=stop,window_sources=clocks,isolation=scope,data_origin="SYNTHETIC"),**extra))
