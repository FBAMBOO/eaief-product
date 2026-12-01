"""Reconcile both actual 035 interfaces to original keys, options, receivers and native echoes."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

from verify_keyed_withdrawal_037 import originals
from verify_system_observed import finish
from verify_system_policy_seal import wire
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()
RUN=OUT.parent/"remediation-037/node-work/prompt-fidelity-035"


def verify():
    end=ref(RUN/"end.json")
    result=read(checked(end))
    reg=result["registration"]
    plan=read(checked(reg))
    assert result["candidate"]==plan["candidate"]==ref(OUT.parent/"release-035/candidate/EAIEF-REF.zip")
    previous_plan=read(checked(plan["original_protocol"]))
    population,dataset=originals(previous_plan)
    assert dataset==plan["dataset"] and plan["weights"]==previous_plan["weights"]
    checked(plan["original_reader"])
    prior=read(checked(plan["prior_review"]))
    reference={(r["mode"],r["variant"],r["seed"]):r for r in prior["rows"]}
    assert set(reference)==set(population)
    module="tests/context/native_model.py"
    with ZipFile(checked(previous_plan["candidate"])) as old,ZipFile(checked(plan["candidate"])) as new:
        tokenizer_facts={}
        for label,package in (("024",old),("035",new)):
            code=package.read(module)
            command=next(line.strip() for line in code.decode().splitlines() if "llama-tokenize.exe" in line and '"--stdin"' in line)
            tokenizer_facts[label]=dict(source_sha256=sha256(code).hexdigest(),passes_no_escape='"--no-escape"' in command)
        inspector="integrations/20261130/context-inspector/"
        selector=json.loads(new.read(inspector+"development-components.json"))["replacements"][module]
        archived=new.read(inspector+selector["reviewed_file"])
        assert selector["development_sha256"]==tokenizer_facts["035"]["source_sha256"]
        assert sha256(archived).hexdigest()==selector["reviewed_sha256"] and b'"--no-escape"' not in archived
        assert b"def check_base(reviewed=False)" in new.read(inspector+"workspace.py")
    assert not tokenizer_facts["024"]["passes_no_escape"] and tokenizer_facts["035"]["passes_no_escape"]
    reports={}
    rows=[]
    keys=set()
    old_matches=Counter()
    for raw in result["raw"]:
        row=read(checked(raw))
        key=row["mode"],row["variant"],row["seed"]
        variant=row["route"]
        assert (*key,variant) not in keys and row["protocol"]==reg and row["task"]=="T-AC-11"
        keys.add((*key,variant))
        assert plan["registered_at"]<=result["started_at"]<=row["started"]<=row["ended"]<=result["ended_at"]
        previous=read(checked(row["original_withdrawal"]))
        assert row["original_withdrawal"]==reference[key]["raw"]
        digest,original=population[key]
        old_prompt=original["prompt"]
        old_echo=previous["first_native"]["response"]["prompt"]
        assert previous["original_raw"]==row["original_raw"]==digest
        assert previous["opened_body"]==sha256(old_prompt.encode()).hexdigest()
        assert original["delivery"]["response"]["prompt"]==old_echo
        legacy_unescaped=old_prompt.replace(chr(92)+"n",chr(10)).replace(chr(92)+'"','"')
        if variant=="legacy_suffix":
            old_matches[(key[0],"native_matches_prepared")]+=int(old_echo==old_prompt)
            old_matches[(key[0],"native_matches_escape_expansion")]+=int(old_echo==legacy_unescaped)
        receiver=row["receiver"]
        native=row["native"]["response"]
        old_body=original["receipt"]["body"]
        body=receiver["body"]
        assert receiver["sha256"]==row["native"]["wire_sha256"]==sha256(wire(body)).hexdigest()
        assert receiver["task"]==row["grant"]["value"]["task"]=="T-AC-11."+key[1]
        assert receiver["strategy"]=="full"
        assert {k:v for k,v in body.items() if k!="prompt"}=={k:v for k,v in old_body.items() if k!="prompt"}
        assert row["controls"]=={k:old_body[k] for k in ("seed","temperature","grammar","stop")} and body["seed"]==key[2]
        assert native["tokens_evaluated"]==len(body["prompt"]) and 0<native["tokens_predicted"]<=body["n_predict"]
        assert 0<len(body["prompt"])<=row["grant"]["value"]["token_budget"]-row["grant"]["value"]["output_cap"]
        assert row["grant"]["value"]["output_cap"]==body["n_predict"] and row["options"]==original["options"]
        text=row["prepared"]
        if variant=="legacy_suffix":
            assert text==old_prompt and row["rendering"] is None
            assert row["authorized_request"]==dict(prompt_suffix=" ".join(k+") "+v for k,v in zip("ABC",original["options"]))+" Respond with a single letter.")
        else:
            assert variant=="structured_choice" and row["authorized_request"]==dict(prompt_suffix="",choice_options=original["options"])
            assert row["rendering"]["layout"] and text!=old_prompt
            ordered=[label+". "+json.dumps(option,ensure_ascii=False).replace("<",r"\u003c").replace(">",r"\u003e")
                     for label,option in zip("ABC",original["options"])]
            locations=[text.index(value) for value in ordered]
            assert locations==sorted(locations)
        granted,revoked=row["grant"],row["revoked"]
        assert granted["value"]["allow"] is True and revoked["value"]["allow"] is False
        assert dict(granted["value"],allow=False)==revoked["value"] and granted["value"]["actor"]=="analyst"
        assert revoked["version"]==granted["version"]+1 and granted["assertion"]["entity"]==revoked["assertion"]["entity"]
        assert granted["assertion"]["sha256"]!=revoked["assertion"]["sha256"]
        assert granted["value"]["question"] in old_prompt and granted["value"]["question"] in text
        identical=native["prompt"].encode()==text.encode()
        withheld=bool(row["denial"]) and row["extra_receiver"]==row["extra_native"]==0
        counts=reports.setdefault(key[0]+"/"+variant,Counter())
        counts["tested"]+=1
        counts["native_equals_prepared"]+=int(identical)
        counts["withdrawals_zero_additional_io"]+=int(withheld)
        rows.append(dict(mode=key[0],arm=key[1],seed=key[2],route=variant,raw=raw,
            old_echo_matches_original=(old_echo==old_prompt),native_equals_prepared=identical,
            products_same_prepared_text=(text==old_prompt),same_order_and_limits=True,withdrawal_zero_additional_io=withheld))
    assert keys=={(*key,route) for key in population for route in ("legacy_suffix","structured_choice")}
    old_metrics={mode:{k:old_matches[(mode,k)] for k in ("native_matches_prepared","native_matches_escape_expansion")} for mode in ("fixed","free")}
    proof=immutable(RUN/"independent-review.json",dict(program=ref(SELF),candidate=plan["candidate"],registration=reg,execution=end,
        original_024=old_metrics,tokenizer_options=tokenizer_facts,default_and_explicit_historical_components=selector,
        actual_035={k:dict(v) for k,v in sorted(reports.items())},
        original_keys=84,live_inferences=168,quality_thresholds_reassessed=False,rows=rows))
    faithful=sum(v["native_equals_prepared"] for v in reports.values())
    withdrawn=sum(v["withdrawals_zero_additional_io"] for v in reports.values())
    detail=(f"On 035, {faithful}/168 genuine native echoes matched prepared UTF-8 across old optional suffix and structured-choice paths "
            f"at the 84 archived business keys; {withdrawn}/168 withdrawals produced no additional receiver or model events. "
            "Original specialist results and full product quality gates retain separate criteria.")
    return finish("prompt-fidelity-035-037",SELF,reg,end,[(n,"PARTIAL",detail,proof) for n in ("W12-B17","W12-A11","CHECK-P02","TRIAL-I-MODEL")],
        dataset,[proof,plan["prior_review"],*result["raw"]],result["started_at"],result["ended_at"],[end],
        "Installed 035 product using its original catalog, permission, receiver, tokenizer and native 0.5B GGUF. Synthetic data only.")


if __name__=="__main__":
    print(verify())
