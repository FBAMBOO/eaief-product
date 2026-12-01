"""Recalculate the relation binding from physical facts, current mappings and original blind grants."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/"remediation-040/identity-catalog-binding"


def verify():
    native=read(BASE/"native.json");plan=read(checked(native["protocol"])); checked(plan["program"])
    for p in plan["packages"].values():
        with ZipFile(checked(p)) as z:
            assert {n:sha256(z.read(n)).hexdigest() for n in plan["identical_members"]}==plan["identical_members"]
    physical={}
    for x in native["physical"]:
        witness=sha256(json.dumps(x["body"],sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()).hexdigest()
        assert witness==x["sha256"] and x["authorized"] and x["body"]["id"]==x["entity"] and x["body"]["source"]==x["source"]
        physical[x["source"],x["entity"]]=x
    assert len(physical)==len(native["physical"])==17
    outcomes={};previous={};expected={"same":"candidate","reversed":"candidate","distinct":"conflict","other_mapping":"conflict","unattested":"conflict"}
    for scenario in native["scenarios"]:
        resolved={}; unmapped=[]; result=scenario["result"]
        for source,entity in scenario["entities"].items():
            row=physical[source,entity];fact=scenario["facts"][source]
            assert row["attested"] and row["sha256"]==fact["evidence"]["sha256"] and fact["status"]=="fact" and row["body"]["value"]==fact["value"]
            key="@mapping/"+json.dumps([source,entity],separators=(",",":"));m=physical.get(("api",key));resolved[source]=(source,entity)
            if m and m["attested"] and m["body"]["value"]["source_sha256"]==row["sha256"]:
                resolved[source]=("ontology",m["body"]["value"]["canonical"])
            else: unmapped.append(source)
        state=scenario["state"];est="candidate" if len(set(resolved.values()))==1 else "conflict"
        assert est==result["status"]==expected[state] and result["published"] is False
        assert {(w["source"],w["entity"],w["sha256"]) for w in result["witnesses"]}=={(s,e,physical[s,e]["sha256"]) for s,e in scenario["entities"].items()}
        assert set(result["roots"])=={physical[s,e]["sha256"] for s,e in scenario["entities"].items()}
        if state=="same": previous=scenario
        if state=="reversed": assert scenario["order"]==previous["order"][::-1] and result==previous["result"]
        outcomes[state]=dict(status=est,current_canonicals=resolved,missing_verified_mapping=unmapped,order=scenario["order"],published=False)
    group=read(checked(plan["identity_native"]));reg=read(checked(group["registration"]));worker=checked(reg["worker"])
    assert "service=ContextService(" in worker.read_text("utf8") and ".native_dispositions(" not in worker.read_text("utf8")
    allowed={"choice_options","model_options","output_cap","prompt_suffix","token_budget"}; fields=None; total=Counter()
    for f in read(checked(group["versions"]["036"]))["raw"]:
        with closing(sqlite3.connect(checked(f).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for raw,h in db.execute("SELECT raw,sha256 FROM cells"):
                assert sha256(raw).hexdigest()==h;r=json.loads(raw); [doc]=r["documents"]
                assert set(r["grant"])==allowed and doc["kind"]=="value" and doc["approved"]
                assert doc["scope"]==r["id"] and doc["root"]=="snapshot/"+r["id"] and doc["source_ref"]["id"]==r["id"]+"/item-0"
                observed=sorted(doc); fields=observed if fields is None else fields; assert fields==observed
                assert not {"endpoints","canonical","identity","mapping","relation"}.intersection(observed)
                total.update(n=1,definition_documents=int(doc["kind"]=="definition"),native_relation_grants=int("native_disposition" in r["grant"]))
    assert total==dict(n=288,definition_documents=0,native_relation_grants=0)
    assert native["query_fields"]==["as_of","domain","grain","known_at","name","unit","use"] and native["model_sends"]==0
    return immutable(BASE/"independent-review.json",dict(program=ref(Path(__file__).resolve()),native=ref(BASE/"native.json"),
        protocol=native["protocol"],previous_signed_scope=plan["prior_relation_acceptance"],blind_end=plan["identity_native"],
        catalog_states=outcomes,physical_rows=len(physical),query_fields=native["query_fields"],original_blind_totals=total,
        original_blind_explicit_grant_keys=sorted(allowed),original_context_document_keys=fields,
        result="Authorized M03 catalog disambiguation consumes reviewed per-occurrence source+entity+source-digest to canonical mappings and compares compatible metric facts at the named unit, grain, domain and times. Its candidate is unpublished. The ordinary model request receives one value document at task scope. Neither the native operation grant, a source-bound definition, nor authoritative mapping rows for the two business identifiers are in that request. The registered native query has no endpoints. A business identity merger or adjudicated same/different pair cannot be inferred from these results.",model_sends=0))


if __name__=="__main__": print(verify())
