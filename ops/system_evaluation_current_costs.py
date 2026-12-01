"""Apply the previously fixed cost and interval estimator to native release 018 measurements."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_cost_016 as historical
from system_evaluation_post_018 import BASE,CAND,f,source

def run():
    old=BASE/"decision-costs-016-r2/protocol.json";out=BASE/"decision-costs-018";out.mkdir(exist_ok=True)
    p=out/"protocol.json";before=f.read(old)
    reg=dict(before,registered_at=before["registered_at"],applied_at=f.read(p)["applied_at"] if p.exists() else f.now(),
        original_method=f.ref(old),candidate=f.ref(CAND),source_protocols=[f.ref(source.folder(m)/"protocol.json") for m in historical.trial.MODES],
        original_estimator=f.ref(Path(historical.__file__).resolve()),driver=f.ref(Path(__file__).resolve()),
        timing_note="The estimator, cluster unit, bootstrap seeds and risk level were fixed before the 018 measurements. This is a later application to that measured population.")
    if p.exists():assert reg==f.read(p)
    else:f.atomic(p,f.encoded(reg))
    historical.OUT=out;historical.trial.folder=source.folder;historical.register=lambda:p
    historical.run()
if __name__=="__main__":run()
