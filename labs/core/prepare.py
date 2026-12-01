"""Materialize unmodified baseline inputs for isolated experiments and register the test matrix."""
import hashlib
import io
import json
from pathlib import Path
import sys
from zipfile import ZipFile

root = Path(sys.argv[1]).resolve()
target = Path(sys.argv[2]).resolve()
target.mkdir(parents=True, exist_ok=False)
out = Path(__file__).resolve().parents[2] / "evidence/core"
index = {}
archive = (root / "EAIEF_F2_E3_zh.zip").read_bytes()
for tag in ["E3", "E2", "E1", "F11"]:
    with ZipFile(io.BytesIO(archive)) as z:
        next_input = None
        for n in z.namelist():
            rel = Path(*n.split("/")[1:])
            if rel.suffix == ".zip":
                if rel.parts[0] == "baseline":
                    next_input = z.read(n)
                continue
            dst = (target / tag / rel).resolve()
            assert dst.is_relative_to(target / tag)
            dst.parent.mkdir(parents=True, exist_ok=True)
            b = z.read(n)
            dst.write_bytes(b)
        index[tag] = hashlib.sha256(archive).hexdigest()
        archive = next_input
plan_zip = next(root.glob("EAIEF_*G1-r1_zh.zip"))
with ZipFile(plan_zip) as z:
    data = json.loads(z.read(next(n for n in z.namelist() if n.endswith("/gates/scope_registry.json"))))
    criteria = json.loads(z.read(next(n for n in z.namelist() if n.endswith("/gates/poc_exit.json"))))
ids = {"A01", "A02", "A07", "A10", "A12"}
cases = {r["adr"]:r for r in data["proposals"] if r["adr"] in ids}
design = {
    "scope": "F0 isolated synthetic characterisation; no organization authorization",
    "archive_sha256": index, "plan_sha256":hashlib.sha256(plan_zip.read_bytes()).hexdigest(),
    "candidates":cases, "criteria":criteria["assertions"],
    "preregistered": {
        "A01": "Compare 400/s and 1600/s for one or up to 16 commits using the same paced inputs. Record end-to-end and commit ack separately, plus failures. Local P95 limit 500 ms for grouped commits only. Two clean PSF installs. Compare application and OS identity separately.",
        "A02": "Pinned 16.16 archive, two roles, 11 row-level tests. Re-run 546 keyed checks then explicit/RLS and isolated tenant reference at 1000/100000/1000000. Replayed older snapshots, validity windows and unresolved keys must fail closed.",
        "A07": "Compare signed two-peer decision and local allowlist on the same ordinary authorised, denied, stale and unavailable requests. Compare PG source and receiver on trace. TLS certificates with coherent CA extensions. All expected denials observed; local P95 50 ms.",
        "A10": "32 version compatibility and 432 load requests R3 with equal 1/8 lanes via real TLS loopback REST/gRPC. All response bodies match signed schemas. Follow with a generated client for restricted POST/GET and independent DB readback. Run in clean instances.",
        "A12": "30 unique business items per channel plus a cut after remote receipt, before local ACK. 60 deliveries acknowledged after recovery. 12800 load events, no partial group commits and no success from unknown replies."
    }
}
prereg = out/"preregistration.json"
payload = json.dumps(design,ensure_ascii=False,indent=2).encode()
if prereg.exists():
    if prereg.read_text(encoding="utf8") != payload.decode("utf8"):
        raise ValueError("Existing preregistration differs")
else:
    prereg.write_bytes(payload)
print(index)

