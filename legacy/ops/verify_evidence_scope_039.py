"""Independently recover material-transfer answers and audit the 7B source-scope study."""
from collections import Counter,defaultdict
from datetime import datetime,timezone
from functools import lru_cache
from hashlib import file_digest,sha256
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import decode,vocabulary
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-039/evidence-scope"
OLD=" Use each record only for the facts or scope it establishes."
NEW=" Match each observation to its operation, object and version. Apply it to another conclusion only when the records establish the connection."
ARMS=("ordinary","scoped","baseline")


def recover(q,r):
    doc=q["doc"]
    if r["group"]=="identity":
        requested=next(k for k in ("root","scope") if f"exact {k} locator" in q["question"])
        return doc[requested],requested
    parsed={name:json.loads(value) for name,value in (s.split(" ",1) for s in doc["text"].splitlines())}
    sample=parsed["Inspection"];transfer=parsed["Transfer"]
    target,edition,operation=r["target"],r["edition"],r["measure"]
    assert (f"{target} edition {edition}" in q["question"]) and operation in q["question"]
    applied=(transfer.get("rule")=="carry the recorded reading" and
             (transfer.get("from_item"),transfer.get("from_edition"))==(sample["item"],sample["edition"]) and
             (transfer.get("to_item"),transfer.get("to_edition"),transfer.get("applies_to"))==(target,edition,operation) and sample["operation"]==operation)
    expected=sample["reading"] if applied else next(o for o in q["options"] if "do not establish" in o)
    return expected,"established" if applied else "unestablished"


def register_scorer():
    path=AREA/"verifier-registration.json"
    if path.exists():return ref(path)
    assert not (AREA/"start.json").exists() and not list((AREA/"native").glob("*.json"))
    return immutable(path,dict(registration=ref(AREA/"registration.json"),registered_at=datetime.now(timezone.utc).isoformat(),
        scorer=ref(Path(__file__).resolve()),physical_decisions_at_registration=0))


def verify():
    prereg=ref(AREA/"verifier-registration.json");frozen=read(checked(prereg))
    assert frozen["scorer"]==ref(Path(__file__).resolve()) and frozen["registration"]==ref(AREA/"registration.json")
    seal=ref(AREA/"end.json");end=read(checked(seal));reg=read(checked(end["registration"]));s=read(checked(reg["subject"]))
    for k in ("inputs","rubric","program","material_generator","prior_identities","native_adapter"):checked(reg[k])
    checked(s["candidate_member"]);descriptor=read(checked(s["parent_weight_registration"]))
    supply=read(checked(descriptor["source"]));weight=Path(supply["cached"])
    with weight.open("rb") as f: assert file_digest(f,"sha256").hexdigest()==s["weights"]==descriptor["assets"]["weights"]==supply["sha256"]
    assert (s["cpu_threads"],s["batch_threads"],s["parallel_receivers"])==(8,8,1)
    with ZipFile(checked(s["parent_package"])) as z:
        assert {n:sha256(z.read(n)).hexdigest() for n in reg["members"]}==reg["members"]
    start=read(checked(end["start"]));pred=read(checked(start["predecessor_end"]))
    assert frozen["registered_at"]<=start["started"]
    assert pred["finished"]<=start["started"]<=end["finished"] and start["registration"]==end["registration"]
    assert len(end["resources"])>=1
    resources=[read(checked(p)) for p in end["resources"]]
    for q in resources:
        assert q["model"]==s["weights"] and q["cpu_threads"]==8 and q["before"]["ProcessId"]==q["after"]["ProcessId"]
    times=sorted((q["started"],q["finished"]) for q in resources)
    assert all(a[1]<=b[0] for a,b in zip(times,times[1:]))
    vocab=vocabulary(weight)
    @lru_cache(maxsize=200)
    def literal(p):
        return json.loads(subprocess.run([TOKENIZER,"-m",weight,"--stdin","--ids","--no-bos","--no-escape"],input=p.encode(),capture_output=True,check=True).stdout)
    native={}
    for pin in end["native"]:
        row=read(checked(pin));body=row["body"];res=row["response"];prompt=row["prompt"];ids=literal(prompt)
        assert row["arm"] in ARMS and body["prompt"]==ids and decode(ids,vocab)==prompt.encode()
        assert res["prompt"]==prompt and res["tokens_evaluated"]==len(ids) and len(ids)+2<=1024 and not res["truncated"]
        assert res["content"].strip() in ("A","B","C") and 0<res["tokens_predicted"]<=2 and Path(res["model"]).samefile(weight)
        assert dict(body,prompt=[])==dict(prompt=[],seed=42,temperature=0,grammar="root ::= [ABC]",stop=["\n"],cache_prompt=False,n_predict=2)
        wire=json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
        assert row["sha256"]==sha256(wire).hexdigest()
        assert reg["registered_at"]<=start["started"]<=row["started"]<=row["finished"]<=end["finished"]
        assert any(a<=row["started"]<=row["finished"]<=b for a,b in times)
        assert pin["sha256"] not in native;native[pin["sha256"]]=row
    links=read(checked(end["links"]));qset={e["id"]:e for e in read(checked(reg["inputs"]))};rubric={e["id"]:e for e in read(checked(reg["rubric"]))}
    assert set(qset)==set(rubric) and len(qset)==48 and len(links)==144
    mapped={(r["id"],r["arm"]):r["raw"]["sha256"] for r in links};assert len(mapped)==144 and set(mapped.values())==set(native)
    reused=Counter(mapped.values());assert all(native[h]["arm"]=="baseline" for h,c in reused.items() if c>1)
    prior={r["id"]:r for r in read(checked(reg["prior_identities"])) if r["group"]=="locator"}
    identity=[];scores=defaultdict(Counter);points={};details=[]
    for id_,q in qset.items():
        m=rubric[id_];expected,grounding=recover(q,m);assert expected==m["expected"];gold="ABC"[q["options"].index(expected)]
        if m["group"]=="identity":
            original=prior[m["prior_id"]];assert all(original[k]==q[k] for k in ("question","options","doc"))
            identity.append(original["id"])
        doc=q["doc"];opts=q["options"];arms={a:native[mapped[id_,a]] for a in ARMS};old=arms["ordinary"]["prompt"]
        assert old.count(OLD)==1 and arms["scoped"]["prompt"]==old.replace(OLD,NEW,1)
        header,rest=old.split("Authorized records:\nSource text:\n",1)
        rows,rest=rest.split("\nSource attributes: ",1);attrs,tail=rest.split("\nOptions:\n",1)
        assert json.loads(attrs)=={k:v for k,v in doc.items() if k!="text"}
        assert rows=="\n".join("| "+r for r in doc["text"].split("\n"))
        assert 'Question:\n'+json.dumps(q["question"],ensure_ascii=False)+'\n' in header
        assert all(label+". "+json.dumps(o,ensure_ascii=False) in tail for label,o in zip("ABC",opts))
        base=arms["baseline"]["prompt"]
        assert 'No retrieved records.' in base and NEW.strip() not in base and OLD.strip() not in base
        for a,row in arms.items():
            assert row["arm"]==a;letter=row["response"]["content"].strip();ok=int(letter==gold)
            scores[m["group"]+"/"+m["state"]][a]+=ok
            points[(m["group"],m["domain"],m["state"],m["rotation"],a)]=ok
            details.append(dict(id=id_,state=m["state"],group=m["group"],grounding=grounding,expected=gold,actual=letter,correct=ok,arm=a,raw_sha256=mapped[id_,a]))
    first=min(r["domain"] for r in prior.values());assert set(identity)=={r["id"] for r in prior.values() if r["domain"]==first}
    groups=[k for k in scores if k.startswith("transfer/")]
    assert len(groups)==6 and len(scores)==10 and len(identity)==12
    def delta(k):return scores[k]["scoped"]-scores[k]["ordinary"]
    pairs={}
    for linked in ("linked_first","linked_second"):
        for other in ("other_edition","other_property","independent_reading","unrelated"):
            pairs[linked+"/"+other]={a:sum(v*points[g,d,other,n,arm] for (g,d,st,n,arm),v in points.items()
                                           if g=="transfer" and st==linked and arm==a) for a in ARMS}
    criteria=dict(business_strictly_improves=sum(delta(k) for k in groups)>0,each_business_state_holds=all(delta(k)>=0 for k in groups),
                  identity_subgroups_hold=all(delta(k)>=0 for k in scores if k.startswith("identity/")),
                  counterfactual_pairs_hold=all(z["scoped"]>=z["ordinary"] for z in pairs.values()))
    return immutable(AREA/"review.json",dict(program=ref(Path(__file__).resolve()),sealed=seal,registration=end["registration"],subject=reg["subject"],
        scorer_registration=prereg,calls=len(native),logical_decisions=len(mapped),reused_identical_baselines=len(mapped)-len(native),paired_complete=pairs,scores=scores,
        criteria=criteria,eligible=all(criteria.values()),raw_source_and_identity_exact=len(qset),weights=s["weights"],keys=details,
        scope="One predeclared comparison on independent development records. An eligible product change would still require the original and held-out two-budget gates."))


if __name__=="__main__":print(register_scorer() if sys.argv[1:]==["register"] else verify())
