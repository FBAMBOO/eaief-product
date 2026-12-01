"""Rebuild the original business and known identity inputs from the archived 036 renderer."""
from collections import Counter
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parent))
from atomic_evidence_042 import install
from run_identity_index_041 import FIELDS,archive_renderer
from system_capability_gate_037 import WEIGHT
from verify_identity_index_041 import cells,canon
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import vocabulary,decode
from verify_system_original_quality_025 import load
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-042"
ORDER=OUT.parent/"remediation-040/order-capability"
IDENTITY=OUT.parent/"remediation-040/identity-transfer"


def run():
    plan=ref(AREA/"protocol.json");protocol=read(checked(plan));assert protocol["inputs_program"]==ref(Path(__file__).resolve())
    assert protocol["candidate_module"]==ref(Path(__file__).with_name("atomic_evidence_042.py"))
    stock=archive_renderer(protocol["stock_package"]);trial=SimpleNamespace(fit_choice_prompt=stock);install(trial)
    blindend=read(checked(protocol["historical_identity_end"]));prior=read(checked(blindend["versions"]["036"]))
    old_identity=cells(prior["raw"])
    regs=read(checked(blindend["registration"]));qs={r["id"]:r for r in read(checked(regs["public"]))}
    orig=read(checked(protocol["historical_original_end"]));oldreg=read(checked(orig["registration"]));public=read(checked(oldreg["public_metadata"]))
    vocab=vocabulary(WEIGHT)
    @lru_cache(maxsize=1024)
    def ids(prompt):
        return json.loads(subprocess.run([TOKENIZER,"-m",WEIGHT,"--stdin","--ids","--no-bos","--no-escape"],input=prompt.encode(),capture_output=True,check=True).stdout)
    outputs={};bound={}
    for domain in ("original","identity"):
        observed={}
        if domain=="original":
            for m in ("fixed","free"):
                for (task,arm,seed),(h,r,_,_) in load(orig["regimes"][m]["rows"]).items():
                    q=public[task]["prompt"]+" Choose the outcome consistent with this request and the scoped records."
                    observed[task,m,arm,seed]=(q,r,h,r["evidence"])
        else:
            for key,(r,h,_,_) in old_identity.items():observed[key]=(qs[key[0]]["question"],r,h,r["documents"])
        packets=[];counts=Counter();modes=Counter()
        for (i,m,a,s),(q,r,h,docs) in sorted(observed.items()):
            records=[canon({k:d[k] for k in FIELDS}).decode() for d in docs];opts=r["options"]
            base,meta=stock(q,records,opts,ids,1022);new,info=trial.fit_choice_prompt(q,records,opts,ids,1022)
            body=r["receipt"]["body"];assert base==r["prompt"]==r["delivery"]["response"]["prompt"]
            assert ids(base)==body["prompt"] and decode(ids(base),vocab)==base.encode()
            assert sha256(canon(body)).hexdigest()==r["receipt"]["sha256"]==r["delivery"]["body_sha256"]
            actual=ids(new);assert decode(actual,vocab)==new.encode() and len(actual)+2<=1024
            same=base==new
            if same:assert actual==body["prompt"]
            else:
                head,tail=base.rsplit("\nOptions:\n",1);prefix,end_=new.rsplit("\nOptions:\n",1)
                assert prefix.startswith(head+"\n") and tail==end_ and info["evidence_note_tokens"]==len(actual)
            counts["identical" if same else "changed"]+=1;modes[m+"/"+a+"/"+("identical" if same else "changed")]+=1
            packets.append(dict(id=i,mode=m,arm=a,seed=s,prior_raw=h,prompt_sha256=sha256(new.encode()).hexdigest(),tokens=len(actual),identical=same,
                                prior_body=sha256(canon(body)).hexdigest(),expected_body=sha256(canon(dict(body,prompt=actual))).hexdigest()))
        assert len(packets)==288
        outputs[domain]=immutable(AREA/(domain+"-packets.json"),packets)
        bound[domain]=dict(totals=counts,per_arm=modes,min_tokens=min(p["tokens"] for p in packets),max_tokens=max(p["tokens"] for p in packets))
    return immutable(AREA/"input-review.json",dict(program=ref(Path(__file__).resolve()),protocol=plan,inputs=outputs,scope=bound,
        fresh_native_inferences=0,real_tokenizer_invocations=ids.cache_info().misses,whole_original_eligible_for_exact_reuse=all(p["identical"] for p in read(checked(outputs["original"])))))

if __name__=="__main__":print(run())
