"""Verify two public distribution receipts for one pinned candidate weight."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit
from urllib.request import urlopen


REPOSITORY = "Qwen/Qwen2.5-1.5B-Instruct-GGUF"
NAME = "qwen2.5-1.5b-instruct-q4_k_m.gguf"
SIZE = 1117320736
DIGEST = "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"
HF = "91cad51170dc346986eccefdc2dd33a9da36ead9"
MS = "e8b19c78f775ccbcf6df15ceace6bb5276f09765"
EVIDENCE = Path(__file__).resolve().parents[1] / "evidence/system-revision/005/evaluation/model-supply-1p5-001"
CACHE = Path(tempfile.gettempdir()) / "eaief_f2_public_assets_v1"


def now():
    return datetime.now(timezone.utc).isoformat()


def save(name, value):
    (EVIDENCE / name).write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def document(name, url):
    with urlopen(url, timeout=30) as response:
        raw = response.read()
    (EVIDENCE / name).write_bytes(raw)
    return {"file": name, "url": url, "sha256": sha256(raw).hexdigest()}


def verify(source):
    name, url = source
    row = {"provider": name, "url": url, "start": now(), "bytes_received": 0}
    digest = sha256()
    local = None
    try:
        with tempfile.NamedTemporaryFile(dir=CACHE, prefix="eaief-public-1p5-", suffix=".partial", delete=False) as out:
            local = Path(out.name)
            with urlopen(url, timeout=50) as response:
                row.update(status=response.status, final_host=urlsplit(response.geturl()).hostname,
                           content_range=response.headers.get("Content-Range"), content_length=response.headers.get("Content-Length"))
                while chunk := response.read(1024 * 1024):
                    if not row["bytes_received"]:
                        row["header_hex"] = chunk[:16].hex()
                    row["bytes_received"] += len(chunk)
                    digest.update(chunk)
                    out.write(chunk)
        row["sha256"] = digest.hexdigest()
        row["verified"] = row["bytes_received"] == SIZE and row["sha256"] == DIGEST
    except (OSError, ValueError) as exc:
        row.update(verified=False, error=type(exc).__name__, detail=str(exc)[:300], http_status=getattr(exc, "code", None))
    finally:
        row["end"] = now()
        save(name + "-transfer.json", row)
    return row, local


def main():
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    if (EVIDENCE / "registration.json").exists():
        raise FileExistsError("Supply run is already registered")
    hf_api = f"https://huggingface.co/api/models/{REPOSITORY}/revision/{HF}?blobs=true"
    hf_file = f"https://huggingface.co/{REPOSITORY}/resolve/{HF}/"
    ms_api = f"https://modelscope.cn/api/v1/models/{REPOSITORY}/repo/files?Revision={MS}&Recursive=true"
    ms_file = f"https://modelscope.cn/api/v1/models/{REPOSITORY}/repo?Revision={MS}&FilePath="
    sources = [("huggingface", hf_file + NAME), ("modelscope", ms_file + NAME)]
    ms_docs = f"https://modelscope.cn/api/v1/models/{REPOSITORY}/repo?Revision="
    metadata = [("hf-files.json", hf_api), ("ms-files.json", ms_api),
                ("hf-model-card.md", hf_file + "README.md"),
                ("ms-model-card.md", ms_docs + "9672140f8bb7338cbcc33536ea1b00126e4f8db7&FilePath=README.md"),
                ("hf-license.txt", hf_file + "LICENSE"),
                ("ms-license.txt", ms_docs + "630d021161d8cd6916bbe2f8b6b9bb03882dce50&FilePath=LICENSE")]
    docs = [document(name, url) for name, url in metadata]
    hf = json.loads((EVIDENCE / "hf-files.json").read_bytes())
    ms = json.loads((EVIDENCE / "ms-files.json").read_bytes())
    hf_row = next(row for row in hf["siblings"] if row["rfilename"] == NAME)
    ms_row = next(row for row in ms["Data"]["Files"] if row["Name"] == NAME)
    assert hf["id"] == REPOSITORY and hf["sha"] == HF and hf["cardData"]["license"] == "apache-2.0"
    assert hf_row["lfs"]["sha256"] == ms_row["Sha256"] == DIGEST and hf_row["size"] == ms_row["Size"] == SIZE
    assert all(b"Apache License" in (EVIDENCE / n).read_bytes() for n in ["hf-license.txt", "ms-license.txt"])
    save("registration.json", dict(scope="Public supply verification only", registered_at=now(), filename=NAME,
                                   upstreams=dict(huggingface=HF, modelscope=MS), expected_bytes=SIZE,
                                   expected_sha256=DIGEST, metadata=docs, sources=sources))
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(verify, sources))
    destination = CACHE / NAME
    published = False
    for row, local in results:
        if row["verified"] and not published:
            if destination.exists():
                with destination.open("rb") as existing:
                    assert file_digest(existing, "sha256").hexdigest() == DIGEST
            else:
                os.rename(local, destination)
            published = True
        if local:
            local.unlink(missing_ok=True)
    save("receipt.json", dict(completed_at=now(), sources=[r for r, _ in results],
                              model=REPOSITORY, filename=NAME, expected_sha256=DIGEST, expected_bytes=SIZE,
                              revisions=dict(huggingface=HF, modelscope_weight=MS), license="Apache-2.0",
                              source_registration_sha256=sha256((EVIDENCE / "registration.json").read_bytes()).hexdigest(),
                              cached=str(destination) if published else None,
                              evaluation_scope="Public-weight supply for a separately registered reference experiment."))
    print(json.dumps({r["provider"]: [r["verified"], r["bytes_received"], r.get("error")] for r, _ in results}))


if __name__ == "__main__":
    main()
