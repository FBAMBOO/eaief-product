"""Reconcile successful or refused 036 decisions to the input preflight and reuse the frozen matrix statistic."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_capability_matrix_037 as earlier
from verify_system_original_quality_025 import load
from verify_system_retrieval_gate_036 import inspect
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable
from verify_order_matrix_preflight_040 import HERE

SELF=Path(__file__).resolve()


def verify():
    from system_order_matrix_040 import admit
    q=admit()
    end_pin=ref(HERE/"end.json");end=read(checked(end_pin))
    reg=read(checked(end["registration"]))
    assert reg["qualification"]==q and reg["matrix_scorer"]==ref(SELF)
    inp=read(checked(read(checked(q))["preflight"]))
    correct_inputs=0
    for mode,part in end["regimes"].items():
        primary=load(part["primary"]);new=load(part["fresh"]);keys=set()
        assert len(primary)==144 and len(new)==864 and not set(primary)&set(new)
        observed={**primary,**new}
        for lane in range(3):
            pin=ref(HERE/"preflight"/mode/f"lane-{lane}.json")
            assert pin in inp["source_inputs"]
            for item in read(checked(pin))["keys"]:
                t,a,s=[item[k] for k in ("task","arm","seed")]
                key=t,a,s
                assert key not in keys
                _,row,_,_=observed[key]
                assert row["prompt"]==item["prompt"] and row["evidence"]==[item["evidence"]] and row["options"]==item["options"]
                assert row["submitted_tokens"]==item["input_tokens"] and bool(row["receipt"])==item["fits"]
                if item["fits"]:assert row["receipt"]["body"]["prompt"]==item["native_ids"]
                keys.add(key);correct_inputs+=1
        assert keys==set(observed)
    assert correct_inputs==2016
    def publish(target,data):
        assert target==HERE/"independent-review.json" and data["program"]==ref(Path(earlier.__file__).resolve())
        return immutable(target,dict(data,program=ref(SELF),statistical_oracle=data["program"],source_preflight=read(checked(q))["preflight"],
            input_reconciliations=correct_inputs,native_model_package=reg["candidate"],specialist_business_effects="NOT_ESTABLISHED_BY_DECISION_MATRIX"))
    original=earlier.HERE,earlier.inspect,earlier.immutable
    try:
        earlier.HERE=HERE
        earlier.inspect=lambda _old,prompt,doc,question,options:inspect("036",prompt,doc,question,options)
        earlier.immutable=publish
        return earlier.verify()
    finally:
        earlier.HERE,earlier.inspect,earlier.immutable=original


if __name__=="__main__":print(verify())
