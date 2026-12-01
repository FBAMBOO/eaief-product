"""Finish the frozen 024 estimator after the original CLI name collision."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_shards_024 as original


if __name__=="__main__":
    original.costs()
    f=original.shard.f
    out=original.shard.BASE/"decision-costs-024"
    recovery=dict(registered_method=f.ref(out/"protocol.json"),original_program=f.ref(Path(original.__file__).resolve()),
        recovery=f.ref(Path(__file__).resolve()),result=f.ref(out/"result.json"),current_shards=f.ref(original.shard.BASE/"benchmark-shards-024/measurements.json"),
        note="The original CLI materialized both official row sets, then a local result dictionary shadowed its final estimator call. This entry invoked that same pre-registered function independently with no inputs, score, stopping rule or model changes.")
    f.atomic(out/"execution.json",f.encoded(recovery))
