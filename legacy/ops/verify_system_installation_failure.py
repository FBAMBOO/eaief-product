"""Record independent non-selection of an installation whose reviewed workspace cannot close its private native files."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_installed import OUT,ROOT,read,ref,checked,save,inventory
def verify(release):
    assert release in ("022","023")
    base=OUT.parent/("release-"+release);candidate=ref(base/"candidate/EAIEF-REF.zip");reg=ref(base/"reviewed-shutdown/run-001/protocol.json");raw=ref(base/"reviewed-shutdown/run-001/observed.json");end=ref(base/"reviewed-shutdown/run-001/execution.json")
    p,r,e=[read(checked(x)) for x in (reg,raw,end)]
    assert p["candidate"]==e["candidate"]==candidate and e["registration"]==reg and raw in e["raw"] and all(checked(i) for i in e["raw"])
    assert p["registered_at"]<=e["started_at"]<=r["started_at"]<=e["ended_at"]
    assert r["views"]==[f"U{i:02d}" for i in range(1,10)] and r["service_closed"] and r["error"]=="PermissionError"
    assert "WinError 32" in r["traceback"] and "source_refs.sqlite" in r["traceback"] and "TemporaryDirectory" in r["traceback"]
    inventory(candidate)
    return save("rejected-installation-"+release,dict(revision="CR-F2-005",candidate=candidate,status="REJECTED_INSTALLATION",release=int(release),evidence=[reg,raw,end,ref(base/"impact.json")],recalculator=ref(Path(__file__).resolve()),finding="Nine reviewed views were served and the service phase closed. The native private directory cleanup then raised Windows sharing violation 32 against the planning source_refs.sqlite file. The outer fault observer exited successfully after recording the actual exception. Ordinary launch evidence persists independently; complete installed-reference eligibility is withheld."))
if __name__=="__main__":print(verify(sys.argv[1]))
