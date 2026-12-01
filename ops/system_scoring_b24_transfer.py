"""Apply identical sealed archival 016-r2 model choices to the 019 M15 entry and compare all 42 native runs."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,now,read,ref,save
from system_trace_release import paths
import system_evaluation_b24 as f

OUT,PKG=paths("019")
PREVIOUS=BASE/"evaluation/B24-workflow-016-r2"
TARGET=OUT/"B24-016-inputs"
ORIGINAL=Path(f.__file__).resolve()
SELF=Path(__file__).resolve()


def compare():
    raw=read(TARGET/"raw.json")
    old=read(PREVIOUS/"raw.json")
    key=lambda v:(v["variant"],v["seed"])
    old_index={key(r):r for r in old["rows"]}
    assert len(raw["rows"])==len(old_index)==42
    assert raw["source_hash"]==old["source_hash"] and raw["original_run_digests"]==old["original_run_digests"]
    kept=("model_pin","source_worker","proposed","interpreted","controls","joint","proposal_guard","repeat1","repeat2","partial","mixed","witness_status","not_run_original","actual_model_proposal")
    pairs=[]
    for row in raw["rows"]:
        prior=old_index[key(row)]
        matches={k:row[k]==prior[k] for k in kept}
        assert all(matches.values())
        assert row["source_worker"]==ref(ROOT/prior["source_worker"]["path"]) and row["raw_database"]==ref(ROOT/row["raw_database"]["path"])
        assert row["raw_database"]!=prior["raw_database"]
        pairs.append(dict(variant=row["variant"],seed=row["seed"],archived_016_model_output=row["model_pin"],
            source=prior["source_worker"],prior_ledger=prior["raw_database"],tested_ledger=row["raw_database"],matches=matches))
    save(TARGET/"paired.json",dict(finished_at=now(),registration=ref(TARGET/"transfer-protocol.json"),candidate=ref(PKG),source_result=ref(PREVIOUS/"result.json"),
        measured=ref(TARGET/"result.json"),native=ref(TARGET/"execution.json"),keys=42,counts={k:sum(r[k] for r in raw["rows"]) for k in ("controls","proposal_guard","joint")},pairs=pairs,
        scope="All 42 historical choices were supplied as ordinary fixture inputs to a new 019 M15 run. These are version-bound compatibility observations of the 019 ledger. The model choices themselves retain 016-r2 provenance."))


if __name__=="__main__":
    f.OUT=TARGET;f.study.CANDIDATE=PKG;f.__file__=str(SELF)
    if len(sys.argv)==2:f.execute(Path(sys.argv[1]))
    else:
        TARGET.mkdir(parents=True)
        save(TARGET/"transfer-protocol.json",dict(registered_at=now(),candidate=ref(PKG),archived_model_release=read(PREVIOUS/"protocol.json")["candidate"],
            source=ref(PREVIOUS/"result.json"),original=ref(ORIGINAL),driver=ref(SELF),fixed_raw=ref(PREVIOUS/"raw.json"),
            expected="All 42 prior model responses are input bytes, two independent arithmetic replays on every new product ledger. Compare actual values, withheld ratings, matrix missing/unknown, safety counters and version digests. Retain all source model errors."))
        f.run();compare()

