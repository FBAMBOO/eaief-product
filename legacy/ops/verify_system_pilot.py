"""Check the exact historical F3 slice that fed the accepted pilot."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT, HISTORY, prior, ref, checked, read, canonical, save

def verify():
    direction, _, current = prior()
    witness = current["nodes"]["RUN-F3"]["completed_run_ledger"]
    snapshot = read(checked(witness))
    chain = ["F3-SLICE","ENTRY-F3","RUN-F3"]
    pins = {k:snapshot["nodes"][k]["receipt"] for k in chain}
    journal = {canonical(row):row for p in (HISTORY/"dispatch/decisions").glob("*.json") for row in read(p)["rows"]}
    for key in chain:
        state = snapshot["nodes"][key]
        row = journal[pins[key]]
        subject = read(checked(state["subject"]))
        review = read(checked(state["review"]))
        assert state["state"] == "ACCEPTED" and row["node"] == key and row["baseline"] == snapshot["baseline"]
        assert subject["candidate"] == ref(HISTORY/"reference-product-012/EAIEF-REF.zip")
        assert row["subject"] == state["subject"] and row["review"] == state["review"]
        assert review["reviewer"] != subject["producer"] and review["nodes"][key]["disposition"] == "ACCEPTED"
        for link in review["nodes"][key]["evidence"]:
            checked(link)
        for dep,pin in row["upstream"].items():
            parent = snapshot["nodes"][dep]
            assert (parent.get("receipt")==pin or parent.get("assessed_scopes",{}).get(pin,{}).get("state")=="ACCEPTED")
    assert journal[pins["ENTRY-F3"]]["upstream"]["F3-SLICE"] == pins["F3-SLICE"]
    assert journal[pins["RUN-F3"]]["upstream"]["ENTRY-F3"] == pins["ENTRY-F3"]
    assert current["nodes"]["RUN-F3"]["receipt"] == pins["RUN-F3"]
    scope = snapshot["nodes"]["F3-SLICE"]
    return save("historical-slice",dict(revision="CR-F2-005",candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        previous_ledger=direction["previous_ledger"],snapshot=witness,node="F3-SLICE",receipt=scope["receipt"],subject=scope["subject"],
        review=scope["review"],recalculator=ref(Path(__file__).resolve()),run_chain=pins,disposition="Historical completed build 012 slice only"))

if __name__ == "__main__":
    print(verify())
