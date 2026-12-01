"""Retokenize the enrolled historical question bytes on the registered 14B tokenizer only."""
from collections import Counter
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_identity_index_041 import canon,cells
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import decode,vocabulary
from verify_system_reuse import OUT,checked,ref,read
from verify_system_root_causes_025 import immutable

area=OUT.parent/"remediation-041/identity-14b"
plan=ref(area/"protocol.json");p=read(checked(plan))
d=read(checked(p["subject"]));parts=[read(checked(pin)) for pin in read(checked(d["source"]))["parts"]]
weight=Path(parts[0]["path"]);vocab=vocabulary(weight)
history=read(checked(p["history"]));rows=cells(read(checked(history["versions"]["036"]))["raw"])
subset={q["id"] for q in read(checked(p["public_branches"]["other_6"]))}
@lru_cache(maxsize=300)
def ids(prompt):
    return json.loads(subprocess.run([TOKENIZER,"-m",weight,"--stdin","--ids","--no-bos","--no-escape"],input=prompt.encode(),capture_output=True,check=True).stdout)
stats=Counter();minimum=1024;maximum=0;items=[]
for (ident,mode,arm,seed),(r,h,_,_) in sorted(rows.items()):
    tokens=ids(r["prompt"])
    assert decode(tokens,vocab)==r["prompt"].encode() and tokens==r["receipt"]["body"]["prompt"] and len(tokens)+2<=1024
    minimum=min(minimum,len(tokens));maximum=max(maximum,len(tokens));stats["all_24"]+=1
    stats["other_6"]+=ident in subset
    items.append([ident,mode,arm,seed,h,sha256(canon(tokens)).hexdigest()])
assert stats=={"all_24":288,"other_6":72}
print(immutable(area/"input-review.json",dict(program=ref(Path(__file__).resolve()),protocol=plan,history=p["history"],
    descriptor=p["subject"],actual_14b_tokenizer_processes=ids.cache_info().misses,native_model_inferences=0,
    counts=stats,minimum_input_tokens=minimum,maximum_input_tokens=maximum,keys_and_token_id_hashes_sha256=sha256(canon(items)).hexdigest())))
