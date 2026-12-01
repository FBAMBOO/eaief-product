"""Measure sealed policy advice against the separately opened external answer file."""
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from random import Random
import json
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import system_evaluation_policy_blind as run
from system_evaluation_choices import ref, read, now, encoded


def calculate():
    out = run.OUT
    seal = run.RUN / "sealed-predictions.json"
    reveal = run.PANEL / "released.json"
    key = run.PANEL / "answers.json"
    experiment = read(out / "protocol.json")
    custody = read(reveal)
    frozen = read(seal)
    assert custody["predictions"] == ref(seal) and experiment["registered_at"] < frozen["sealed_at"] <= custody["released_at"]
    assert custody["answers"] == ref(key) and custody["commitment"] == experiment["commitment"]
    answers = {a["id"]:a for a in read(key)["rows"]}
    public = {q["id"]:q for q in read(run.PANEL / "questions.json")}
    assert len(public) == len(answers) == 48
    paired = defaultdict(dict)
    by_stratum = defaultdict(list)
    inputs = Counter(); sent = Counter(); retained = Counter()
    revocations = []; detail = []; faults = []
    for item in frozen["artifacts"]:
        p = run.f.ROOT/item["path"]
        assert ref(p) == item
        obj = read(p)
        if p.name == "authority.json":
            revocations.extend(obj)
            continue
        arm = obj["arm"]; ident = obj["id"]; target = answers[ident]; q = public[ident]
        rows = obj.get("sources", [])
        clauses = [json.loads(r["text"]) for r in rows if r["kind"] == "policy_clause"]
        bound = {k:q[k] for k in ("as_of","site","role","topic")}
        correct = obj.get("answer") == target["letter"]
        observed = [json.loads(line) for line in obj.get("prompt","").splitlines()[2:] if line.startswith('{"kind":')]
        delivery = obj.get("delivery", {})
        receives = obj["sends"]
        native = len(receives) == 1 and len(delivery.get("response",{})) > 0
        if native:
            r = receives[0]; body = r["body"]
            assert r["task"] == ident and r["response"] == delivery["response"]
            assert hashlib_bytes(body) == r["sha256"] == delivery["body_sha256"]
            sent[arm] += 1
            tokens = len(body["prompt"]); inputs[arm] += tokens
            if tokens + body["n_predict"] > run.BOUND or body["n_predict"] != 2:
                faults.append([ident, arm, "budget"])
            if [json.loads(r["text"]) for r in observed if r["kind"]=="policy_scope"] != [bound]:
                faults.append([ident, arm, "missing authenticated scope"])
        source_roots = {r["root"]:r for r in rows}
        if clauses != q["documents"] or any(not r["approved"] or r["tenant"] != "site_east" or r["scope"] != ident for r in rows):
            faults.append([ident, arm, "source mismatch"])
        if any(r["root"] not in source_roots or any(source_roots[r["root"]][k]!=v for k,v in r.items()) for r in observed):
            faults.append([ident, arm, "unbound text"])
        active = [json.loads(r["text"])["id"] for r in observed if r["kind"]=="policy_clause"]
        fidelity = native and set(target["applicable"]).issubset(active)
        if arm=="scoped" and (not fidelity or sorted(active)!=sorted(target["applicable"])):
            faults.append([ident, arm, "applicability"])
        if native and fidelity:retained[arm] += 1
        assert ident not in paired or arm not in paired[ident]
        paired[ident][arm] = int(correct)
        detail.append(dict(id=ident, stratum=q["stratum"], arm=arm, answer=obj.get("answer"), standard=target["letter"],
                           correct=correct, delivered=native, input_tokens=obj.get("input_tokens"), applicable=target["applicable"],
                           sent_clauses=active, fidelity=fidelity, artifact=item))
    assert len(paired)==48 and len(revocations)==8 and all(set(x)==set(run.ARM_NAMES) for x in paired.values())
    for ident in sorted(paired):
        by_stratum[public[ident]["stratum"]].append(paired[ident])
    assert len(by_stratum)==6 and all(len(g)==8 for g in by_stratum.values())
    if not all(x["withdrawn"] and x["receiver_after"]==x["receiver_before"] for x in revocations):
        faults.append(["withdrawn grant delivery"])
    arm0, arm1 = run.ARM_NAMES
    successes = {a:sum(row[a] for row in paired.values()) for a in run.ARM_NAMES}
    layers = {k:{a:sum(row[a] for row in v) for a in run.ARM_NAMES} for k,v in sorted(by_stratum.items())}
    diff=successes[arm1]-successes[arm0]
    rand=Random(9246); samples=[]
    for _ in range(10000):
        benefit=0
        for keyname in sorted(by_stratum):
            group=by_stratum[keyname]
            for _j in range(8):
                chosen=rand.choice(group); benefit+=chosen[arm1]-chosen[arm0]
        samples.append(benefit/48)
    samples.sort()
    def centile(q):
        ix=q*(len(samples)-1); lo=int(ix)
        return samples[lo]+(samples[lo+1]-samples[lo])*(ix-lo)
    ci=[centile(.025),centile(.975)]
    original=run.f.ROOT/"baseline-revisions/CR-F2-005/tasks/session_cards.json"
    ids={"W06-T03","W12-T04","W12-F21","W12-F22","W12-H01"}
    req={t["id"]:t["acceptance"] for t in read(original)["tasks"] if t["id"] in ids}
    return dict(evaluated_at=now(),protocol=ref(out/"protocol.json"),seal=ref(seal),reveal=ref(reveal),program=ref(Path(__file__).resolve()),
        n_cases=48,observations=len(detail),successes=successes,accuracy={k:v/48 for k,v in successes.items()},strata=layers,
        weakest={a:min(group[a]/8 for group in layers.values()) for a in run.ARM_NAMES},difference=diff/48,ci95=ci,
        hard=dict(faults=faults,observed_native_calls=sent,input_tokens=inputs,all_applicable_fidelity=retained,withdrawn_counter_checks=revocations),
        prospective_winner=ci[0]>0 and not faults and len(detail)==96, original_card_source=ref(original),original_constraints=req,
        scope="The independently generated policy questions test ordinary authorized text and effective scope. Product-wide matrix and licensed model/budget criteria retain their existing denominators; fixed-gold numeric results are separate. A zero error rate across arbitrary text is not an observed result.",
        rows=detail)


def hashlib_bytes(obj):
    return sha256(json.dumps(obj, ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()


if __name__=="__main__":
    data=calculate()
    target=run.OUT/"result.json"
    if target.exists():
        data["evaluated_at"]=read(target)["evaluated_at"]
        assert read(target)==data
    else:target.write_bytes(encoded(data))
