"""Replay both upstream-inspired checks and bind the cited code and licenses to their Git objects."""
from hashlib import sha1, sha256
from pathlib import Path
import runpy
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable


def verify():
    area = OUT.parent / "remediation-040"
    study = ref(area / "upstream-graphiti/study.json")
    graph = read(checked(study))
    archive = ref(area / "upstream-graphiti/pinned-upstream.zip")
    assert graph["license"] == "Apache-2.0" and graph["commit"] == "700953e0850d582763017d51e2ed674ff10fbc8a"
    with ZipFile(checked(archive)) as z:
        assert set(z.namelist()) == set(graph["upstream_files"]) and b"Apache License" in z.read("LICENSE")
        for path, pin in graph["upstream_files"].items():
            data = z.read(path)
            assert sha256(data).hexdigest() == pin["sha256"]
            assert sha1(b"blob " + str(len(data)).encode() + b"\x00" + data).hexdigest() == pin["blob_sha1"]
    temporal = read(checked(graph["local_replay"]))
    assert runpy.run_path(str(checked(temporal["program"])))["run"]() == graph["local_replay"]
    assert len(temporal["cases"]) == 14 and all(row["confirmed"] is row["expected"] for row in temporal["cases"])
    local = ref(area / "oss-filter/review.json")
    result = read(checked(local))
    assert runpy.run_path(str(checked(result["verifier"])))["verify"]() == local
    qdrant = read(checked(result["supply"]))
    assert qdrant["git_commit"] == "bfb4438d1a4ff5a4fd4a1d9e4f4fe81b46d170d3"
    return immutable(OUT.parent / "remediation-041/row-index/upstream-review.json", dict(
        program=ref(Path(__file__).resolve()), graphiti_source=study, retained_graphiti_blobs=archive,
        temporal_replay=graph["local_replay"], temporal_conditions=len(temporal["cases"]),
        qdrant_replay=local, qdrant_supply=result["supply"], qdrant_selection=result["original_synthetic_documents"],
        scope="Temporal and endpoint binding in a synthetic resolver and payload selection in the actual embedded Qdrant. Model answers and F4 admission are assessed separately."))


if __name__ == "__main__":
    print(verify())
