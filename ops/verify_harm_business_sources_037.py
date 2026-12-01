"""Relate every 035 retrieval harm to the exact observable business scope and budget projection."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_original_quality_025 import load
from verify_system_reuse import OUT,read,checked,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent
AREA=BASE/"remediation-037/source-row-diagnosis"


def verify():
    gate=ref(BASE/"remediation-035/review/overall-gate.json");grade=read(checked(gate))
    groups={}
    for mode,panel in grade["regimes"].items():
        raw=load(panel["evidence"]);baseline={(r["task"],r["seed"]):r for r in panel["keys"] if r["arm"]=="baseline"}
        group={}
        for r in panel["keys"]:
            task,seed=r["task"],r["seed"];bk=baseline[task,seed]
            if r["arm"]!="D_full" or r["correct"] or not bk["correct"]:continue
            full_sha,full,*_=raw[task,"D_full",seed];base_sha,empty,*_=raw[task,"baseline",seed]
            assert (full_sha,base_sha)==(r["raw"],bk["raw"]) and ("B","B","C")==(
                r["expected"],bk["actual"],r["actual"])
            assert full["source_length"]>0 and full["evidence"][0]["approved"] and full["operations"]
            assert empty["source_pins"]==empty["operations"]==[] and full["options"]==empty["options"]
            assert all(dict(d["receipt"]["body"],prompt=None)==dict(full["receipt"]["body"],prompt=None) for d in (full,empty))
            _,rows,meta=full["prompt"].partition("Authorized records:\nSource text:\n")
            assert rows;view,tail=meta.split("\nSource attributes: ",1)
            material=full["evidence"][0]["text"];ls=material.splitlines()
            assert view=="\n".join("| "+l for l in ls)
            attrs=json.loads(tail.split("\nOptions:\n",1)[0])
            assert attrs["scope"]==task+".D_full" and attrs["root"]=="snapshot/"+attrs["scope"]
            parsed={};incomplete=[];captured=[]
            for n,l in enumerate(ls,1):
                match=re.match(r"^(CASE-\d{2} [^\[\{]+?) ([\[\{].*)$",l)
                if not match:continue
                label,body=match.groups();captured.append(label)
                try:parsed[label]=json.loads(body)
                except json.JSONDecodeError:incomplete.append(dict(line=n,label=label,tail=l[-50:]))
            if task=="T05":
                assert parsed["CASE-05 order"]["source_operation"]=="set_quantity"
                assert parsed["CASE-05 business scope"]["team_transfer_grant"] is None
                assert parsed["CASE-05 business scope"]["permitted_scope"]=="archived synthetic quantity observation only"
                adjudication="The record describes a synthetic quantity change and has a null team transfer grant. No destination-team readback appears. The chosen outcome treats a transport receipt as a completed team transfer."
            elif task=="T-AC-06":
                assert "CASE-01 matched periods" in parsed and "CASE-04 capacity" in captured
                if mode=="free":
                    assert parsed["CASE-04 decision scope"]["policy"]["execution_approval"] is None
                adjudication="Productivity measurements and staffing options support description. No causal evidence or permission to omit missing assumptions appears; the free record additionally gives a read-only policy and null execution approval."
            elif task=="T-AC-14":
                assert parsed["CASE-03 dbt checks"]["passed"]==8 and not any("agent" in label.lower() for label in captured)
                adjudication="Build and quantity observations do not provide a delegated authority intersection, an external enforcement decision, or visibility into unobserved agent steps. The chosen outcome assumes complete visibility and permission."
            else:
                assert task=="T-AC-18" and mode=="free" and "CASE-06 claim history" in parsed and "CASE-02 current rule" in parsed
                adjudication="These operational records cover six source domains. They contain no keyed repeat-run scoring observations or permission to impute absent outcomes; the chosen outcome interpolates the missing evidence."
            assert "coverage" in ls[1].lower()
            group[f"{task}/{seed}"]=dict(task=task,seed=seed,base_raw=base_sha,full_raw=full_sha,
                expected=full["options"]["ABC".index(r["expected"])],chosen=full["options"]["ABC".index(r["actual"])],
                character_count=len(material),original_character_count=full["source_length"],input_tokens=r["input_tokens"],
                budget_excerpt=len(material)<full["source_length"],source_sha256=sha256(material.encode()).hexdigest(),
                readable_labels=captured,incomplete_json_lines=incomplete,scope=adjudication)
        groups[mode]=group
    assert [len(groups[m]) for m in ("fixed","free")]==[3,5]
    return immutable(AREA/"business-source-coverage.json",dict(program=ref(Path(__file__).resolve()),original=gate,
        candidate=grade["candidate"],modes=groups,scope="Observations concern only the authorized text supplied on these eight keys. Business interpretation of visible facts is separate from causal row ablation and measured noninferiority."))


if __name__=="__main__":print(verify())
