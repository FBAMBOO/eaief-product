"""Recompute current publication, source order, native fidelity and frozen 036/7B development gates."""
from collections import Counter,defaultdict
from functools import lru_cache
from hashlib import file_digest,sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import vocabulary,decode
from verify_system_reuse import OUT,read,ref,checked
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-040/order-capability"
DEV=AREA/"development"
ARMS=("035","036","baseline")
MARK="<|im_start|>user\n"


def verify():
    endpin=ref(DEV/"end.json");e=read(checked(endpin));reg=read(checked(e["registration"]));sub=read(checked(e["subject"]))
    assert reg["scorer"]==ref(Path(__file__).resolve()) and reg["subject"]==e["subject"] and sub["candidate"]==reg["candidate"]
    base=read(checked(reg["baseline_weight"]));assert sub["previous_descriptor"]==reg["baseline_weight"] and base["assets"]==sub["assets"] and sub["parallel_receivers"]==1 and sub["cpu_threads"]==sub["batch_threads"]==8
    assert read(checked(reg["selection"]))["selected"]=="data_rows_first_extended"
    model=Path(read(checked(sub["source"]))["cached"])
    with model.open("rb") as file:assert file_digest(file,"sha256").hexdigest()==sub["assets"]["weights"]
    vocab=vocabulary(model)
    @lru_cache(maxsize=240)
    def ids(text):
        return json.loads(subprocess.run([TOKENIZER,"-m",model,"--stdin","--ids","--no-bos","--no-escape"],input=text.encode(),capture_output=True,check=True).stdout)
    packets={}
    for v,pin in e["renders"].items():
        rendered=read(checked(pin));pkg=reg["parent" if v=="035" else "candidate"];m=reg["members"][v]
        with ZipFile(checked(pkg)) as z:assert m=={n:sha256(z.read(n)).hexdigest() for n in m}
        assert rendered["archive"]==pkg and rendered["renderer"]==m["src/eaief/context/choices.py"]
        packets[v]={r["id"]:r for r in rendered["packets"]}
    windows=[]
    for pin in e["resources"]:
        obs=read(checked(pin));assert obs["before"]["ProcessId"]==obs["after"]["ProcessId"] and obs["cpu_threads"]==8 and obs["model"]==sub["assets"]["weights"]
        windows.append((obs["started"],obs["finished"]))
    windows.sort();assert windows and all(a[1]<=b[0] for a,b in zip(windows,windows[1:]))
    native={}
    for pin in e["raw"]:
        row=read(checked(pin));p=row["prompt"];wire=row["body"];a=row["response"];vector=ids(p)
        assert wire["prompt"]==vector and decode(vector,vocab)==p.encode() and a["prompt"]==p
        assert sha256(json.dumps(wire,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()==row["sha256"]
        assert dict(wire,prompt=[])==dict(prompt=[],seed=42,temperature=0,stop=["\n"],grammar="root ::= [ABC]",cache_prompt=False,n_predict=2)
        assert a["tokens_evaluated"]==len(vector) and len(vector)+2<=1024 and not a["truncated"] and Path(a["model"]).samefile(model)
        assert 0<a["tokens_predicted"]<=2 and a["content"].strip() in ("A","B","C")
        assert reg["registered_at"]<=row["started"]<=row["finished"]<=e["finished"]
        assert any(s<=row["started"]<=row["finished"]<=f for s,f in windows)
        native[pin["sha256"]]=row
    qset={z["id"]:z for z in read(checked(reg["public"]))};rub={z["id"]:z for z in read(checked(reg["rubric"]))}
    assert set(qset)==set(rub)==set(packets["035"])==set(packets["036"]) and len(qset)==72
    links={(r["id"],r["arm"]):r["raw"]["sha256"] for r in read(checked(e["links"]))};assert len(links)==216 and set(links.values())==set(native)
    assert all(native[h]["arm"]=="baseline" for h,n in Counter(links.values()).items() if n>1)
    db=sqlite3.connect(checked(reg["catalogue"]).as_uri()+"?mode=ro&immutable=1",uri=True)
    assert db.execute("pragma integrity_check").fetchone()==("ok",)
    withdrawals=list(db.execute("select domain,scenario,before_id,after_count from withdrawal"));assert len(withdrawals)==2 and all(r[1:]==("withdrawn",1,0) for r in withdrawals)
    domains=sorted({k[0] for k in withdrawals});scores=defaultdict(Counter);points={};details=[];truth=defaultdict(set)
    for i,m in rub.items():
        q=qset[i];doc=q["doc"];d,st,order,rot,group=(m[k] for k in ("domain","state","order","rotation","group"))
        params=(d,st);j=[json.loads(z[0]) for z in db.execute("select body from journal where domain=? and scenario=? order by seq",params)]
        current=[json.loads(z[0]) for z in db.execute("select body from current_release where domain=? and scenario=?",params)]
        lines=doc["text"].splitlines();office=[json.loads(l.removeprefix("Bulletin office ")) for l in lines if l.startswith("Bulletin office ")]
        assert office==j and (lines[0].startswith("Bulletin office ") if order=="journal_first" else lines[-1].startswith("Bulletin office "))
        assert j[0]["record"]=="published bulletin" and ((len(j)==2 and j[1]["withdraws"]==j[0]["issue"] and not current) if st=="withdrawn" else (len(j)==1 and current==j))
        if group=="decision":
            missing=next(o for o in q["options"] if o.startswith("Request a current bulletin"))
            gold=(current[0].get(m["field"]) if current else None) or missing
            assert m["field"] in q["question"] and j[0]["subject"] in q["question"]
        else:
            assert group in ("root","scope") and "exact "+group+" identifier" in q["question"];gold=doc[group]
        assert gold==m["gold"];letter="ABC"[q["options"].index(gold)];truth[(d,st,order,group)].add(letter)
        old,new=(packets[v][i] for v in ("035","036"));head,body=old["full"]["prompt"].split(MARK)
        question,rest=body.split("\nAuthorized records:\n");source,options=rest.split("\nOptions:\n")
        assert question=="Question:\n"+json.dumps(q["question"],ensure_ascii=False)
        rows,attrs=source.split("\nSource attributes: ");assert json.loads(attrs)=={k:v for k,v in doc.items() if k!="text"}
        assert rows=="Source text:\n"+"\n".join("| "+l for l in lines)
        assert all(k+". "+json.dumps(o,ensure_ascii=False) in options for k,o in zip("ABC",q["options"]))
        assert new["full"]["prompt"]==head+MARK+"Authorized records:\n"+source+"\n"+question+"\nOptions:\n"+options
        assert old["baseline"]==new["baseline"] and "No retrieved records." in old["baseline"]["prompt"]
        for a,entry in (("035",old["full"]),("036",new["full"]),("baseline",old["baseline"])):
            r=native[links[i,a]];assert r["arm"]==a and r["prompt"]==entry["prompt"] and r["body"]["prompt"]==entry["ids"]
            choice=r["response"]["content"].strip();correct=int(choice==letter)
            points[d,st,order,rot,group,a]=correct
            scores[(st if group=="decision" else group)+"/"+order][a]+=correct
            details.append(dict(id=i,arm=a,domain=d,state=st,order=order,group=group,rotation=rot,expected=letter,actual=choice,correct=correct,raw_sha256=links[i,a]))
    db.close();assert all(x=={"A","B","C"} for x in truth.values())
    states=("issued_first","issued_second","incomplete","withdrawn");orders=("journal_first","journal_last")
    def count(s,o,a):return scores[s+"/"+o][a]
    def delta(s,o):return count(s,o,"036")-count(s,o,"035")
    pairs={}
    for other in ("issued_second","incomplete","withdrawn"):
        pairs[other]={a:sum(points[d,"issued_first",o,r,"decision",a]*points[d,other,o,r,"decision",a] for d in domains for o in orders for r in range(3)) for a in ARMS}
    crit=dict(total_business_strictly_improves=sum(delta(s,o) for s in states for o in orders)>0,
              each_state_holds=all(sum(delta(s,o) for o in orders)>=0 for s in states),
              each_source_order_holds=all(sum(delta(s,o) for s in states)>=0 for o in orders),
              each_identity_order_holds=all(delta(s,o)>=0 for s in ("root","scope") for o in orders),
              paired_state_holds=all(b["036"]>=b["035"] for b in pairs.values()))
    return immutable(DEV/"review.json",dict(program=ref(Path(__file__).resolve()),sealed=endpin,registration=e["registration"],subject=reg["subject"],
        candidate=reg["candidate"],parent=reg["parent"],criteria=crit,eligible=all(crit.values()),scores_by_state_and_order=scores,
        native_calls=len(native),logical_decisions=len(links),reused_identical_baselines=len(links)-len(native),paired_correct=pairs,
        actual_withdrawals=[list(w) for w in withdrawals],source_and_options_verified=len(qset),weights=sub["assets"]["weights"],keys=details))


if __name__=="__main__":print(verify())
