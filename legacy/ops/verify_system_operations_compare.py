"""Compare the two preregistered durable-commit workloads and inspect the 015 invariants."""
from collections import Counter
from math import ceil, isclose
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT, read, ref, checked, digest, save
from verify_system_operations import db_extract
import json


def verify():
    trials=OUT.parent/"operations"
    result={};all_raw=[]
    for ver in ("013","015"):
        test=trials/"commit-latency"/ver
        run=test/"run-001"
        protocol=read(test/"protocol.json")
        assert protocol["injected_commit_reply_delay_seconds"]==.004
        opened=read(run/"opened.json");closed=read(run/"closed.json")
        assert opened["protocol"]==ref(test/"protocol.json") and closed["opened"]==ref(run/"opened.json")
        reported={r["mode"]:r for r in closed["results"]}
        for link in closed["artifacts"]:
            checked(link)
        modes={}
        for k in protocol["modes"]:
            folder=run/k
            commits=read(folder/"primary-commit-replies.json")
            assert all(b-a>=4_000_000 for a,b in commits)
            records=read(folder/"primary.json")["observations"]
            before=db_extract(folder/"primary.sqlite")
            after=db_extract(folder/"standby.sqlite")
            assert before[:2]==after[:2] and ("health","OK",600) in before[2] and ("health","DENIED_OR_NOT_FOUND",200) in before[2]
            scaled={}
            for proposal in protocol["load"]:
                rate=proposal["rate"]
                obs=[r for r in records if r["request"].startswith(f"health-{rate}-")]
                assert len(obs)==400 and len({r["request"] for r in obs})==400
                wait=sorted(r["end"]-r["planned"] for r in obs)
                p95=wait[ceil(.95*len(wait))-1]/1e6
                assert isclose(p95,reported[k]["load"][str(rate)]["p95_ms"])
                scaled[str(rate)]=p95
            modes[k]={"p95_ms":scaled,"commits":len(commits)}
            all_raw.extend(ref(folder/n) for n in ("primary-commit-replies.json","primary.json","primary.sqlite","standby.sqlite"))
        result[ver]=modes
        all_raw.extend([ref(test/"protocol.json"),ref(run/"opened.json"),ref(run/"closed.json")])
    assert all(v["commits"]==810 and min(v["p95_ms"].values())>500 for v in result["013"].values())
    assert all(v["commits"]==210 and max(v["p95_ms"].values())<=500 for v in result["015"].values())
    directory=trials/"015/lifecycle"
    manifest=read(directory/"manifest.json")
    for name,pin in manifest["evidence"].items():
        assert ref(directory/name)["sha256"]==pin
    observations=[json.loads(v) for v in (directory/"checks.jsonl").read_bytes().splitlines()]
    assert len(observations)==260 and all(o["actual"]==o["expected"] for o in observations)
    batch=read(trials/"015/batch-atomicity.json")
    assert batch["candidate"]==protocol["candidate"]
    checked(batch["runner"])
    actual=batch["results"]
    assert all(v[0]=="DatabaseError" for v in actual["failed_commit"].values()) and len(actual["failed_commit"])==4
    assert all(v[0]=="Denied" for v in actual["after_revocation"].values()) and len(actual["after_revocation"])==4
    assert not set(actual["failed_commit"]).intersection(dict(actual["final_native_audit"]))
    return save("operations-commit-comparison",dict(scope="Paired 4ms commit confirmation delay within the tested single-host four profiles",
        profiles=result,lifecycle=ref(directory/"manifest.json"),regression_assertions=260,
        atomicity=ref(trials/"015/batch-atomicity.json"),row_scope="Transaction-failure and role observations preserved by the native exerciser.",
        evidence=all_raw,recalculator=ref(Path(__file__).resolve())))
if __name__=="__main__":
    print(verify())
