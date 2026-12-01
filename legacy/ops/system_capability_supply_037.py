"""Acquire one official 7B weight into the machine cache, binding two published manifests."""
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import shutil
import sys
from urllib.parse import urlsplit
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
from system_choice_operations_025 import freeze, trial

AREA = trial.BASE / "remediation-037/model-capability"
SUPPLY = AREA / "supply"
MODEL = "Qwen/Qwen2.5-7B-Instruct-GGUF"
FILENAME = "qwen2.5-7b-instruct-q3_k_m.gguf"
WEIGHT = Path(os.environ["LOCALAPPDATA"]) / "Temp/eaief_f2_public_assets_v1" / FILENAME
DIGEST = "a96b16179dc6cc9afdf0cf7a96a80c199cbd00b9be207c3465be21cb721cca5e"
SIZE = 3808391072
HF = "bb5d59e06d9551d752d08b292a50eb208b07ab1f"
MS = "ca25fe6bfac5cd7256a78392baca70947eea2061"


def read(path):
    return json.loads(path.read_bytes())


def file_hash(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def acquire():
    SUPPLY.mkdir(parents=True,exist_ok=True)
    WEIGHT.parent.mkdir(parents=True,exist_ok=True)
    protocol = SUPPLY / "registration.json"
    receipt = SUPPLY / "receipt.json"
    if receipt.exists():
        assert read(receipt)["sha256"] == file_hash(WEIGHT) == DIGEST and WEIGHT.stat().st_size == SIZE
        return trial.pin(receipt)
    hf = "https://huggingface.co/"
    ms = f"https://modelscope.cn/api/v1/models/{MODEL}/repo"
    docs = {
        "hf-manifest.json": f"{hf}api/models/{MODEL}/revision/{HF}?blobs=true",
        "ms-manifest.json": f"{ms}/files?Revision={MS}&Recursive=true",
        "hf-license.txt": f"{hf}{MODEL}/resolve/{HF}/LICENSE",
        "ms-license.txt": f"{ms}?Revision={MS}&FilePath=LICENSE",
    }
    for key, url in docs.items():
        dest = SUPPLY / key
        if not dest.exists():
            with urlopen(url, timeout=35) as response:
                data = response.read()
            dest.write_bytes(data)
    h = read(SUPPLY / "hf-manifest.json")
    m = read(SUPPLY / "ms-manifest.json")
    primary = next(row for row in h["siblings"] if row["rfilename"] == FILENAME)
    secondary = next(row for row in m["Data"]["Files"] if row["Name"] == FILENAME)
    license_row = next(row for row in m["Data"]["Files"] if row["Name"] == "LICENSE")
    assert h["id"] == MODEL and h["sha"] == HF and h["cardData"]["license"] == "apache-2.0"
    assert primary["lfs"]["sha256"] == secondary["Sha256"] == DIGEST
    assert primary["size"] == secondary["Size"] == SIZE and m["Success"]
    assert (SUPPLY / "hf-license.txt").read_bytes() == (SUPPLY / "ms-license.txt").read_bytes()
    assert file_hash(SUPPLY / "ms-license.txt") == license_row["Sha256"]
    assert b"Apache License" in (SUPPLY / "hf-license.txt").read_bytes()
    urls = [f"{ms}?Revision={secondary['Revision']}&FilePath={FILENAME}", f"{hf}{MODEL}/resolve/{HF}/{FILENAME}"]
    freeze(protocol,dict(registered_at=read(protocol)["registered_at"] if protocol.exists() else trial.stamp(),
        repo=MODEL,filename=FILENAME,bytes=SIZE,sha256=DIGEST,license="Apache-2.0",download_urls=urls,
        manifests={k:dict(url=v,local=trial.pin(SUPPLY/k)) for k,v in docs.items()},
        permission=trial.pin(trial.BASE/"evaluation/model-supply-1p5-001/admission.json"),
        method="One public weight file in the external machine cache. Compare the official immutable Hugging Face and ModelScope trees and licenses. Stream directly to a candidate file and atomically publish only after matching the common SHA-256 and byte length."))
    if not WEIGHT.exists():
        assert shutil.disk_usage(WEIGHT.parent).free > SIZE + 512*1024**2
        partial = WEIGHT.with_suffix(".037.partial")
        for url in urls:
            start = trial.stamp()
            try:
                with urlopen(url,timeout=60) as response, partial.open("wb") as out:
                    final_host = urlsplit(response.geturl()).hostname
                    shutil.copyfileobj(response,out,length=4*1024**2)
                assert partial.stat().st_size == SIZE and file_hash(partial) == DIGEST
            except (OSError, AssertionError) as error:
                count = partial.stat().st_size if partial.exists() else 0
                freeze(SUPPLY/("attempt-"+start.replace(":","-")+".json"),dict(start=start,end=trial.stamp(),url=url,bytes=count,error=type(error).__name__))
                continue
            os.replace(partial,WEIGHT)
            freeze(SUPPLY/"transfer.json",dict(start=start,end=trial.stamp(),url=url,final_host=final_host,bytes=SIZE,sha256=DIGEST))
            break
    assert WEIGHT.is_file() and WEIGHT.stat().st_size == SIZE and file_hash(WEIGHT) == DIGEST
    with WEIGHT.open("rb") as f:
        assert f.read(4) == b"GGUF"
    freeze(receipt,dict(verified_at=trial.stamp(),sha256=DIGEST,bytes=SIZE,cached=str(WEIGHT),license="Apache-2.0",
        source=trial.pin(protocol),transfer=trial.pin(SUPPLY/"transfer.json"),program=trial.pin(Path(__file__).resolve())))
    return trial.pin(receipt)


if __name__ == "__main__":
    print(acquire())
