"""Publish 024 rows using the validated per-card representation and compare actual 018 peers."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_current_shards as shard
import system_matrix_retest_018 as old
import system_matrix_retest_024 as current

def costs(registration_only=False):
    import system_evaluation_cost_016 as method
    f=shard.f;out=shard.BASE/"decision-costs-024";out.mkdir(exist_ok=True)
    historical=shard.BASE/"decision-costs-018/protocol.json";previous=f.read(historical)
    path=out/"protocol.json"
    plan=dict(previous,candidate=f.ref(current.PKG),parent_protocol=f.ref(historical),
        applied_at=f.read(path)["applied_at"] if path.exists() else f.now(),
        source_protocols=[f.ref(current.folder(mode)/"protocol.json") for mode in ("fixed","free")],
        driver=f.ref(Path(__file__).resolve()),timing_note="The original estimator, bootstrap size, seed and cluster unit are fixed. This application uses only the current 024 timestamps, counters and native model receipts.")
    if path.exists():assert f.read(path)==plan
    else:f.atomic(path,f.encoded(plan))
    if not registration_only:
        method.OUT=out;method.trial.folder=current.folder;method.register=lambda:path;method.run()


if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]=="register":
        costs(True);sys.exit(0)
    shard.OUT=shard.BASE/"benchmark-shards-024"
    shard.CAND=current.PKG;shard.source=current;shard.matrix=old
    shard.run()
    f=shard.f;summary=f.read(shard.OUT/"result.json");costs={}
    for mode in ("fixed","free"):
        data=f.read(current.folder(mode)/"result.json")
        costs[mode]=dict(eligible=data["measurements"],correct=data["correct"],by_arm=data["stats"],superior=data["superior"],
            noninferior=data["noninferior"],ci=data["full_minus_baseline_95"],actual_native=f.ref(current.folder(mode)/"result.json"),
            identical_semantic_observations_vs_018=summary["source"][mode]["same"])
    artifact=dict(candidate=f.ref(current.PKG),cross_version=f.ref(shard.OUT/"result.json"),driver=f.ref(Path(__file__).resolve()),
        official_schema=summary["schema"],current_fixed_and_free=costs,scope="The native records and current timestamps are from 024. The comparison reads each 018 row by its original hash. A bounded decision is not an entire business outcome.")
    f.atomic(shard.OUT/"measurements.json",f.encoded(artifact))
    costs()
