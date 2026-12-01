"""Independently reconcile 033 boundary receipts, native slots, source inputs and actual stop reasons."""
from collections import Counter
from contextlib import closing
from hashlib import file_digest,sha256
import json
from pathlib import Path
import re
import sqlite3
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_overall_gate_030 import MODEL,native_tokens
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_reuse import OUT,ref,read,checked
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/"remediation-033"
AREA=BASE/"native-context-slot/attempt-002"
CONTROLS={"window-4c9e32940170":1021,"window-4816bdb3dbff":1022,"window-b121efb49450":1023}


def body_hash(body):
    return sha256(json.dumps(body,ensure_ascii=False,separators=(",",":"),sort_keys=True).encode()).hexdigest()


def archived(sources):
    cases={}
    for panel in ("regression","fresh"):
        end=read(checked(sources[panel]));reg=read(checked(end["registration"]))
        public={x["id"]:x for x in read(checked(reg["public"]))}
        with closing(sqlite3.connect(checked(reg["source"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as s:
            assert dict(s.execute("select id,body from records"))=={k:q["record"] for k,q in public.items()}
        for pin in end["raw"]:
            with closing(sqlite3.connect(checked(pin).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                for key,seed,raw,h in db.execute("select id,seed,raw,sha256 from cells where arm='D_full' and mode='free'"):
                    assert sha256(raw).hexdigest()==h
                    row=json.loads(raw);delivery=row["delivery"]
                    if not delivery or delivery["input_tokens"]!=1022 or not delivery["response"]["truncated"]:continue
                    q=public[key];key=(panel,key,seed)
                    assert key not in cases and delivery["response"]["stop_type"]=="eos"
                    cases[key]=dict(question=q["question"],text=q["record"],pin=h,grant=row["grant"],docs=row["documents"],
                                    prompt=row["prompt"],receipt=row["receipt"],delivery=delivery)
        assert sum(k[0]==panel for k in cases)==9
    budget=read(checked(sources["budget"]));plan=read(checked(budget["registration"]))
    public={x["id"]:x for x in read(checked(plan["public"]))}
    for pin in budget["raw"]:
        row=read(checked(pin));k=row.get("id")
        if k not in CONTROLS:continue
        obs=row["initial"];q=public[k]
        assert len(obs["receiver"])<=1
        cases["budget",k,42]=dict(question=q["question"],text=q["record"],pin=pin["sha256"],grant=row["grant"],
            docs=row["documents"],prompt=row["prompt"],receipt=next(iter(obs["receiver"]),None),delivery=obs.get("receipt"))
    assert len(cases)==21
    return cases


def report_slot(profile):
    advertised=profile["props"].get("default_generation_settings",{}).get("n_ctx")
    active=[int(s["n_ctx"]) for s in profile.get("slots",[]) if "n_ctx" in s]
    log_fields={}
    for line in profile["physical_context_log"]:
        for k,n in re.findall(r"\b(n_ctx(?:_per_seq|_slot)?)\s*=\s*(\d+)",line):
            log_fields.setdefault(k,set()).add(int(n))
    stated=set(active)
    for key in ("n_ctx_slot","n_ctx_per_seq"):stated.update(log_fields.get(key,set()))
    if advertised is not None:stated.add(int(advertised))
    assert len(stated)==1 and profile["props"].get("total_slots")==1 and log_fields
    return dict(requested=profile["requested"],per_slot=stated.pop(),props=advertised,slots=active,
                native_log_values={k:sorted(v) for k,v in log_fields.items()},build=profile["props"].get("build_info"))


def verify():
    fin=AREA/"end.json";end=read(fin);reg=read(checked(end["registration"]))
    retry=read(AREA/"retry.json");first=read(checked(retry["original"]))
    assert "win32crypt" in checked(retry["error"]).read_text(errors="replace") and checked(retry["program"])
    for field in ("archive","sources","weights","profiles","logical_limit","output_cap","selection","design"):
        assert first[field]==reg[field]
    assert checked(first["material"]).read_bytes()==checked(reg["material"]).read_bytes()
    assert reg["archive"]==ref(OUT.parent/"release-033/candidate/EAIEF-REF.zip") and reg["profiles"]==[1024,1025]
    assert (reg["logical_limit"],reg["output_cap"])==(1024,2)
    with MODEL.open("rb") as f:assert file_digest(f,"sha256").hexdigest()==reg["weights"]
    approved=Path(__file__).resolve().parents[1]/".runtime/verified/E3/supply/evidence/native/release-sources.json"
    binaries={x["path"]:x["sha256"] for x in read(approved)["llama"]["exe_files"]}
    runtime={}
    for name in ("llama-server.exe","llama-tokenize.exe"):
        with (TOKENIZER.parent/name).open("rb") as f:runtime[name]=file_digest(f,"sha256").hexdigest()
        assert runtime[name]==binaries[name]
    with ZipFile(checked(reg["archive"])) as z:
        members={p:sha256(z.read(p)).hexdigest() for p in ("src/eaief/context/__init__.py","src/eaief/context/choices.py",
                                                            "tests/context/native_model.py","tests/context/context_fixture.py")}
    cases=archived(reg["sources"]);material=read(checked(reg["material"]))
    assert len(material)==len(cases)
    for m in material:
        r=cases[m["panel"],m["id"],m["seed"]]
        assert (m["question"],m["record"],m["grant"],m["historical"])==(r["question"],r["text"],r["grant"],r["pin"])
        assert m["expected_request"]==(r["receipt"]["sha256"] if r["receipt"] else None)
    hosts={};results={};details=[];normalized_echo=Counter()
    for pin in end["profiles"]:
        p=read(checked(pin));cap=p["requested"];assert cap in reg["profiles"] and cap not in hosts
        assert reg["registered_at"]<=p["started"]<=p["ended"]
        hosts[cap]=report_slot(p);seen=set();actual_posts=0
        for row in p["rows"]:
            key=row["panel"],row["id"],row["seed"];prior=cases[key]
            assert key not in seen;seen.add(key)
            assert row["prompt"]==prior["prompt"] and row["documents"]==prior["docs"]
            assert [d["text"] for d in row["documents"]]==[prior["text"]]
            encoded=native_tokens(row["prompt"]);grant=prior["grant"];assert (grant["token_budget"],grant["output_cap"])==(1024,2)
            assert row["input_tokens"]==len(encoded)
            obs=row["initial"];withdrawn=row["withdrawn"]
            assert withdrawn["error_type"]=="PermissionError" and not withdrawn["receiver"] and not withdrawn["native_posts"]
            posts=len(obs["receiver"]);assert posts==obs["native_posts"]==int(prior["receipt"] is not None)
            actual_posts+=posts
            if key[0]=="budget":
                counts=[value for name,value in row["rendering"].items() if name.endswith("_tokens") and isinstance(value,int)]
                assert (len(encoded) if posts else min(counts))==CONTROLS[key[1]]
            if not posts:
                assert len(encoded)+2>1024 and obs["error_type"]=="ValueError" and obs["error"]=="Context exceeds the authorized token budget"
                results[cap,key]=dict(sent=False,shortest=min(counts))
                continue
            [receipt]=obs["receiver"];delivery=obs["delivery"];response=delivery["response"];historical=prior["delivery"]["response"]
            assert receipt==prior["receipt"] and receipt["sha256"]==body_hash(receipt["body"])==delivery["body_sha256"]
            assert receipt["body"]==dict(prompt=encoded,n_predict=2,cache_prompt=False,**grant["model_options"])
            assert len(encoded)+2<=1024 and response["tokens_evaluated"]==len(encoded)==delivery["input_tokens"]
            assert response["timings"]["predicted_n"]==response["tokens_predicted"] and 0<response["tokens_predicted"]<=2
            assert Path(response["model"]).samefile(MODEL) and response["generation_settings"]==historical["generation_settings"]
            assert response["prompt"]==historical["prompt"]
            echo_mode="identical" if response["prompt"]==row["prompt"] else "escaped_newlines_decoded" if response["prompt"]==row["prompt"].replace("\\n","\n") else "other_native_echo"
            normalized_echo[echo_mode]+=1
            letter=response["content"].strip();assert letter in ("A","B","C")
            option=grant["choice_options"]["ABC".index(letter)]
            record=dict(sent=True,native_input_tokens=len(encoded),tokens_generated=response["tokens_predicted"],stop_type=response["stop_type"],
                stopped=response["stop"],stop_word=response["stopping_word"],truncated=response["truncated"],letter=letter,
                option_sha256=sha256(option.encode()).hexdigest(),request_sha256=receipt["sha256"],echo=echo_mode)
            if cap==1024:
                assert [response[k] for k in ("content","stop","stop_type","stopping_word","truncated","tokens_predicted")]==[
                    historical[k] for k in ("content","stop","stop_type","stopping_word","truncated","tokens_predicted")]
            results[cap,key]=record
        assert seen==cases.keys() and actual_posts==p["native_posts"]==20
        assert {(x["input_tokens"],x["requested_output"]) for x in p["host_guard"]}=={(1023,2),(1,3),(1,-1)}
        assert all(x["denial"] and x["native_posts"]==0 for x in p["host_guard"])
    assert set(hosts)=={1024,1025} and hosts[1024]["build"]==hosts[1025]["build"]
    summary=Counter()
    for key in sorted(cases):
        before=results[1024,key];after=results[1025,key]
        if key[0]!="budget":
            assert before["truncated"] and before["native_input_tokens"]==1022
            summary.update(exact_fill_keys=1,cleared=int(not after["truncated"]),same_choice=int(before["letter"]==after["letter"]),
                same_stop_eos=int(before["stop_type"]==after["stop_type"]=="eos" and before["stopped"] and after["stopped"]),
                two_generated_on_both=int(before["tokens_generated"]==after["tokens_generated"]==2))
        details.append(dict(panel=key[0],id=key[1],seed=key[2],prior_raw=cases[key]["pin"],stock=before,alternative=after))
    return immutable(AREA/"independent-review.json",dict(verifier=ref(Path(__file__)),end=ref(fin),registration=end["registration"],
        retry=ref(AREA/"retry.json"),archive=reg["archive"],members=members,approved_runtime=ref(approved),binary_hashes=runtime,
        physical_slot_increased=hosts[1025]["per_slot"]>hosts[1024]["per_slot"],
        profiles=hosts,matched_original=summary,original_source_comparisons=42,prompt_echo_comparisons=normalized_echo,
        post_withdrawal_refusals=42,host_budget_refusals=6,published_control_sizes=CONTROLS,rows=details,
        scope="Interpret the server's eos and stop flags, native token counts, chosen option and original echo. The endpoint did not export generated token IDs. Historical scores and formal qualification remain separately recorded."))


if __name__=="__main__":print(verify())
