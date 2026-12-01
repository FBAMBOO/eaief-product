"""Reopen package requests, selected source bytes and separately released labels."""
from collections import Counter, defaultdict
from pathlib import Path
import json
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_policy_product as exp
from system_evaluation_policy_score import hashlib_bytes
from system_evaluation_choices import ROOT, ref, read, now, encoded


def selected(q,arm):
    if arm=="native_full":return q["documents"]
    current=[d for d in q['documents'] if d["known_at"]<=q["as_of"] and d["valid_from"]<=q["as_of"]<d["valid_to"]
             and all(d[k]=="*" or d[k]==q[k] for k in ("site","role","topic"))]
    identity=lambda d:tuple(d[k] for k in ("id","site","role","topic"))
    return [d for d in current if all(x["revision"]<=d["revision"] for x in current if identity(x)==identity(d))]


def evaluate():
    binding=read(exp.OUT/"protocol.json");end=read(exp.RUN/"end.json")
    assert ref(exp.PKG)==binding["candidate"] and ref(exp.OUT/"protocol.json")==end["protocol"]
    old_seal=read(exp.trial.RUN/"sealed-predictions.json")
    frozen={}
    for a in old_seal["artifacts"]:
        path=ROOT/a["path"]
        if path.name=="authority.json":continue
        assert ref(path)==a
        r=read(path);frozen[r["id"],r["arm"]]=r
    results={}
    for period,repo in zip(exp.ROLLS,(exp.OLD,exp.NEW)):
        manifest=exp.RUN/period/"sealed-predictions.json";assert ref(manifest)==end["panels"][period]
        seal=read(manifest);open_key=read(repo/"released.json")
        if period=="unseen":assert open_key["predictions"]==ref(manifest) and seal["sealed_at"]<=open_key["released_at"]
        gold={row["id"]:row for row in read(repo/"answers.json")["rows"]}
        questions={q["id"]:q for q in read(repo/"questions.json")}
        outcomes=[];totals=Counter();calls=Counter();cost=Counter();fails=[];groups=defaultdict(Counter)
        for h in seal["artifacts"]:
            p=ROOT/h["path"];assert ref(p)==h
            row=read(p);key=row["id"];arm=row["arm"];q=questions[key];answer=gold[key]
            approved=selected(q,arm);records=row.get("sources",[])
            clauses=[json.loads(r["text"]) for r in records if r["kind"]=="policy_clause"]
            anchors=[json.loads(r["text"]) for r in records if r["kind"]=="policy_scope"]
            expected_strategy="full" if arm=="native_full" else "policy_scope"
            checks=dict(scope=anchors==[{k:q[k] for k in ("site","role","topic","as_of")}],clauses=clauses==approved,
                  source_authority=all(r["approved"] and r["tenant"]=="site_east" and r["scope"]==key and r["source_sha256"] for r in records),
                  native_package=(row.get("formal",{}).get("compression",{}).get("strategy")==expected_strategy),
                  single_receiver=len(row["sends"])==1)
            eq=None; actual=bool(row.get("delivery"));pred=row.get("answer")
            if actual:
                d=row["delivery"];rx=row["sends"][0];body=rx["body"]
                parsed=[json.loads(line) for line in row["prompt"].splitlines()[2:] if line.startswith('{"kind":')]
                checks.update(complete_rendering=[a["text"] for a in parsed]==[r["text"] for r in records],
                    native_receipt=rx["task"]==key and rx["strategy"]==expected_strategy and rx["response"]==d["response"]
                        and hashlib_bytes(body)==rx["sha256"]==d["body_sha256"],
                    budget=len(body["prompt"])+body["n_predict"]<=1024 and body["n_predict"]==2 and body["cache_prompt"] is False,
                    input_binding=row["question"]==q["question"] and row["options"]==q["options"])
                calls[arm]+=1;cost[arm]+=len(body["prompt"])
            if period=="replay":
                prev=frozen[key,arm]
                eq=dict(prompt=row.get("prompt")==prev.get("prompt"),native_request=actual and row["sends"][0]["body"]==prev["sends"][0]["body"],
                        decoded_content=actual and row["delivery"]["response"]["content"]==prev["delivery"]["response"]["content"])
                checks.update(eq)
            success=actual and pred==answer["letter"]
            totals[arm]+=int(success);groups[q["stratum"]][arm]+=int(success)
            if not actual or not all(checks.values()):fails.append([key,arm,[k for k,v in checks.items() if not v]])
            outcomes.append(dict(id=key,arm=arm,stratum=q["stratum"],answer=pred,standard=answer["letter"],correct=success,
                  selected_ids=[(d["id"],d["revision"]) for d in clauses],checks=checks,prior_equivalence=eq,raw=h))
        results[period]=dict(n=len(gold),scored=len(outcomes),correct=dict(totals),strata={k:dict(v) for k,v in groups.items()},
            calls=dict(calls),input_tokens=dict(cost),integrity_failures=fails,rows=outcomes,seal=ref(manifest),
            reveal=ref(repo/"released.json"),answers=ref(repo/"answers.json"))
    controls={}
    for note in read(exp.RUN/"boundaries.json"):
        t=note["task"]; obs=note["observed"]; primary=next(iter(obs.values()))
        if t in ("bad_clause","missing","untyped"):ok=bool(primary.get("error")) and primary['receiver_delta']==0
        elif t=="legacy":ok=(obs["default"]["prompt"]==obs["full"]["prompt"] and
            obs["default"]["context"]==obs["full"]["context"] and obs["default"]["formal"]=="full")
        else:
            clauses=[json.loads(r["text"]) for r in primary["sources"] if r["kind"]=="policy_clause"]
            ok=(primary["formal"]=="policy_scope" and len([r for r in primary["sources"] if r["kind"]=="policy_scope"])==1 and
                (clauses==[] if t=="no_match" else [(v["revision"],v["text"]) for v in clauses]==[(2,"Second."),(2,"Third.")]))
        controls[t]=ok
    crypto=[]
    for h in end["revocations"]:
        p=ROOT/h["path"];assert h==ref(p)
        crypto.extend(read(p))
    assert len(crypto)==8
    return dict(candidate=ref(exp.PKG),protocol=ref(exp.OUT/"protocol.json"),end=ref(exp.RUN/"end.json"),
        program=ref(Path(__file__).resolve()),controls=controls,zero_sends_after_revocation=sum(x["withdrawn"] and x["receiver_delta"]==0 for x in crypto),
        panels=results,conclusion="The old 48 pairs measure cross-package regression. The fresh 12 pairs are a separate descriptive check across six layers, including ambiguity. Preserve errors and the original full-product matrix failure. Only the bounded ordinary typed-policy route is in scope.")


if __name__=="__main__":
    obj=evaluate();p=exp.OUT/"result.json"
    if p.exists():assert read(p)==json.loads(encoded(obj))
    else:p.write_bytes(encoded(obj))
