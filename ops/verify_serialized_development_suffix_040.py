"""Match the installed native answer prefix before applying the unchanged preregistered scoring rules."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_serialized_development_040 as scoring
from verify_system_policy_seal import now
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()
AREA=scoring.AREA
unpack_previous=scoring.unpack
PREFIX="The best answer is "


def unpack(text,doc,question,options,arm):
    assert text.endswith("<|im_end|>\n<|im_start|>assistant\n"+PREFIX)
    return unpack_previous(text[:-len(PREFIX)],doc,question,options,arm)


def register():
    path=AREA/"scorer-parser-addendum.json"
    protocol=ref(AREA/"protocol.json");p=read(checked(protocol))
    assert p["scorer"]==ref(Path(scoring.__file__).resolve())
    if path.exists():
        old=read(path);assert old["program"]==ref(SELF) and old["protocol"]==protocol;return ref(path)
    assert not any(q.exists() for q in (scoring.BASE/"review.json",AREA/"start.json",scoring.PANEL/"opened.json",AREA/"native.sqlite"))
    material=read(checked(p["packets"]))
    assert all(v["text"].endswith("<|im_end|>\n<|im_start|>assistant\n"+PREFIX) for v in material["prompts"].values())
    return immutable(path,dict(registered_at=now(),program=ref(SELF),protocol=protocol,original_scorer=p["scorer"],
        commitment=p["commitment"],observed_templates=len(material["prompts"]),
        correction="The pre-run public input check found the 035 native suffix ends with the literal assistant prefix 'The best answer is '. Check that exact suffix before parsing the same three visible options. No native probe output, benchmark threshold, input, option, sample or sealed key changes."))


def verify():
    addendum=ref(AREA/"scorer-parser-addendum.json");a=read(checked(addendum))
    assert a["program"]==ref(SELF) and a["original_scorer"]==ref(Path(scoring.__file__).resolve())
    assert a["registered_at"]<=read(AREA/"start.json")["started"]
    original_unpack=scoring.unpack;original_publish=scoring.immutable
    def publish(path,data):
        assert path==AREA/"review.json" and data["program"]==a["original_scorer"]
        return immutable(path,dict(data,program=ref(SELF),scoring_rules=a["original_scorer"],input_parser_addendum=addendum))
    try:
        scoring.unpack=unpack;scoring.immutable=publish
        return scoring.verify()
    finally:
        scoring.unpack=original_unpack;scoring.immutable=original_publish


if __name__=="__main__":
    print(register() if sys.argv[1:]==["register"] else verify())
