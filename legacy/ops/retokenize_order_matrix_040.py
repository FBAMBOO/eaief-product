"""Independently tokenize only prepared text, with the pinned native tokenizer and no receiver."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import file_digest,sha256
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_reuse import OUT,ROOT,checked,read,ref
from verify_system_root_causes_025 import immutable

HERE=OUT.parent/"remediation-040/order-capability/matrix"
SELF=Path(__file__).resolve()


def run(mode):
    assert mode in ("fixed","free")
    protocol=ref(HERE/"protocol.json");p=read(checked(protocol))
    lanes=[ref(HERE/"preflight"/mode/f"lane-{n}.json") for n in range(3)]
    path=HERE/"native-token-review"/(mode+".json")
    asset=read(checked(p["descriptor"]));model=Path(read(checked(asset["source"]))["cached"])
    binary=sha256(TOKENIZER.read_bytes()).hexdigest()
    release=ref(ROOT/".runtime/verified/E3/supply/evidence/native/release-sources.json")
    assert {i["path"]:i["sha256"] for i in read(checked(release))["llama"]["exe_files"]}[TOKENIZER.name]==binary
    with model.open("rb") as f:assert file_digest(f,"sha256").hexdigest()==asset["assets"]["weights"]
    texts={}
    for lane in lanes:
        for row in read(checked(lane))["keys"]:
            text=row["prompt"]
            tag=sha256(text.encode()).hexdigest()
            assert texts.setdefault(tag,text)==text
    def actual(item):
        key,text=item
        response=subprocess.run([TOKENIZER,"-m",model,"--stdin","--ids","--no-bos","--no-escape"],
            input=text.encode("utf8"),capture_output=True,timeout=45,check=True)
        ids=json.loads(response.stdout);assert all(type(i) is int for i in ids)
        return key,dict(count=len(ids),ids_sha256=sha256(json.dumps(ids,separators=(",",":")).encode()).hexdigest())
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=dict(pool.map(actual,sorted(texts.items())))
    return immutable(path,dict(program=ref(SELF),protocol=protocol,subject=p["descriptor"],model=asset["assets"]["weights"],
        native_tokenizer=TOKENIZER.name,binary_sha256=binary,qualified_supply=release,source_lanes=lanes,mode=mode,
        input_flag_set=["--stdin","--ids","--no-bos","--no-escape"],distinct_prompts=len(results),tokens=results))


if __name__=="__main__":print(run(sys.argv[1]))
