"""Check the exact single-line source data and independent 035/7B diagnostic criteria."""
from collections import Counter,defaultdict
from contextlib import closing
from functools import lru_cache
from hashlib import file_digest,sha256
from itertools import product
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_original_quality_025 import load
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import vocabulary,decode
from verify_system_reuse import OUT,read,ref,checked
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-040/serialized-source"
USER="<|im_end|>\n<|im_start|>user\n"
FIELDS=("kind","known","root","scope","text","unit","valid_from","valid_until")


def verify():
    seal=ref(AREA/"end.json");e=read(checked(seal));reg=read(checked(e["registration"]))
    assert reg["scorer"]==ref(Path(__file__).resolve());checked(reg["program"])
    start=read(checked(e["start"]));assert start["registration"]==e["registration"]
    assert [x["path"] for x in start["predecessors"]]==reg["deferred_until"]
    for pin in start["predecessors"]:
        before=read(checked(pin));when=before.get("finished") or before.get("sealed_at")
        assert when and when<=start["started"]
    original=read(checked(reg["original"]));baseplan=read(checked(original["registration"]));grade=read(checked(reg["original_grade"]))
    assert original["candidate"]==reg["candidate"]==grade["candidate"] and baseplan["descriptor"]==reg["descriptor"]
    desc=read(checked(reg["descriptor"]));model=Path(read(checked(desc["source"]))["cached"])
    with model.open("rb") as file: assert file_digest(file,"sha256").hexdigest()==grade["model_sha256"]==desc["assets"]["weights"]
    with ZipFile(checked(reg["candidate"])) as z:assert sha256(z.read("src/eaief/context/choices.py")).hexdigest()==reg["member_sha256"]
    vocab=vocabulary(model)
    @lru_cache(maxsize=128)
    def token_ids(p):return json.loads(subprocess.run([TOKENIZER,"-m",model,"--stdin","--ids","--no-bos","--no-escape"],input=p.encode(),capture_output=True,check=True).stdout)
    windows=[]
    for pin in e["resources"]:
        r=read(checked(pin));assert r["model"]==desc["assets"]["weights"] and r["cpu_threads"]==8 and r["before"]["ProcessId"]==r["after"]["ProcessId"]
        windows.append((r["started"],r["finished"]))
    windows.sort();assert windows and all(a[1]<=b[0] for a,b in zip(windows,windows[1:]))
    panel={}
    for mode in ("fixed","free"):
        rows=load(original["regimes"][mode]["rows"])
        protocol=read(checked(baseplan["sources"][mode]["parent"]));codes=read(checked(protocol["preexisting_key"]))
        golds={r["id"]:r["expected"] for r in read(checked(protocol["standard"]))["tasks"]}
        for (t,a,s),(_,r,_,_) in rows.items():
            if a!="D_full":continue
            base=rows[t,"baseline",s][1];key=codes[t][str(s)];assert r["options"]["ABC".index(key)]==golds[t]
            bf=base["delivery"]["response"]["content"].strip();ff=r["delivery"]["response"]["content"].strip()
            if (bf==key)!=(ff==key):
                panel[mode,t,s]=(base,r,key,"harm" if bf==key else "gain",rows[t,a,s][0])
    assert len(panel)==8 and all(Counter(x[3] for k,x in panel.items() if k[0]==m)=={"harm":2,"gain":2} for m in ("fixed","free"))
    original_expanded=read(checked(reg["stored_expanded"]));pinned=read(checked(reg["expanded_grade"]));checked(original_expanded["registration"])
    native={};reused={}
    for source,sql,dest in ((e["raw"],"select * from cells",native),(original_expanded["raw"],"select * from cells",reused)):
        with closing(sqlite3.connect(checked(source).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            assert db.execute("pragma integrity_check").fetchone()==("ok",)
            for m,t,s,c,t0,t1,raw,digest in db.execute(sql):
                assert sha256(raw).hexdigest()==digest
                if dest is native:assert start["started"]<=t0<=t1<=e["finished"] and any(a<=t0<=t1<=b for a,b in windows)
                dest[m,t,s,c]=(digest,json.loads(raw))
    assert len(native)==48 and len(reused)==80
    input_cells=read(checked(reg["packets"]));assert len(input_cells)==64
    labels={"_".join(x) for x in product(("data","empty"),("original","neutral"),("expanded","json"))}
    observed={};summaries=defaultdict(Counter);details=[];seen=set();tokens=Counter()
    for item in input_cells:
        m,t,s=(item[n] for n in ("mode","task","seed"));data,loc,view=(item[n] for n in ("contents","identity","view"));cond=item["condition"]
        key=(m,t,s,cond);assert cond=="_".join((data,loc,view)) and cond in labels and key not in seen;seen.add(key)
        base,full,correct,direction,origin=panel[m,t,s];assert origin==item["original_full_raw"]
        from_prior=(loc=="original" and view=="expanded")
        pin,r=(reused[m,t,s,data+"_rows_first_plain"] if from_prior else native[key])
        assert (pin if from_prior else None)==item["prior_raw"]
        p=item["prompt"];native_body=r["body"];assert r["prompt"]==p
        source={k:full["evidence"][0][k] for k in FIELDS}
        if data=="empty":source["text"]="No retrieved records."
        if loc=="neutral":source.update(root="snapshot/item",scope="item")
        system,user=p.split(USER);baseline_system,baseline_user=base["prompt"].split(USER)
        assert system==baseline_system and user.startswith("Authorized records:\n")
        raw,tail=user.removeprefix("Authorized records:\n").rsplit("\nQuestion:\n",1)
        assert tail==baseline_user.rsplit("\nQuestion:\n",1)[1]
        decoded={}
        if view=="json":
            assert len(raw.splitlines())==1
            decoded=json.loads(raw)
        else:
            text,attrs=raw.removeprefix("Source text:\n").rsplit("\nSource attributes: ",1);decoded=json.loads(attrs)
            expected=source["text"].replace("\\","\\\\").replace("<","\\u003c").replace(">","\\u003e").replace("\r","\\r")
            assert text=="\n".join("| "+v for v in expected.split("\n"));decoded["text"]=source["text"]
        assert decoded==source
        ids=token_ids(p);assert native_body["prompt"]==ids and len(ids)==item["tokens"] and decode(ids,vocab)==p.encode()
        assert {k:v for k,v in native_body.items() if k!="prompt"}=={k:v for k,v in full["receipt"]["body"].items() if k!="prompt"}
        wire=json.dumps(native_body,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
        assert sha256(wire).hexdigest()==r.get("submitted_sha256",r.get("body_sha256"))
        result=r["response"];letter=None;ok=False
        if result is None:assert len(ids)+2>1024 and not from_prior
        else:
            assert len(ids)+2<=1024 and result["prompt"]==p and Path(result["model"]).samefile(model)
            assert result["tokens_evaluated"]==len(ids) and 0<result["tokens_predicted"]<=2
            letter=result["content"].strip();ok=letter==correct and not result["truncated"]
        success=summaries[m+"/"+cond];success[direction+"_n"]+=1;success[direction+"_correct"]+=int(ok)
        tokens.update(served=int(result is not None),within_budget=int(len(ids)+2<=1024),preexisting_native=int(from_prior),fresh=int(not from_prior))
        details.append(dict(mode=m,task=t,seed=s,direction=direction,condition=cond,correct=ok,gold=correct,actual=letter,original_raw=origin,native_raw=pin,reused=from_prior,tokens=len(ids)))
    assert set(seen)=={(*key,c) for key in panel for c in labels}
    for m in ("fixed","free"):
        result=summaries[m+"/data_original_json"]
        observed[m]=dict(repaired_harms=result["harm_correct"],retained_gains=result["gain_correct"],harms=result["harm_n"],gains=result["gain_n"],
            passes=result["harm_correct"]>=1 and result["gain_correct"]==result["gain_n"]==2)
    return immutable(AREA/"review.json",dict(program=ref(Path(__file__).resolve()),registration=e["registration"],sealed=seal,candidate=reg["candidate"],
        descriptor=reg["descriptor"],original_grade=reg["original_grade"],all_conditions=summaries,eligible_form="data_original_json",
        development_screen=observed,eligible_for_new_development=all(q["passes"] for q in observed.values()),decisions=tokens,
        keys=details,scope="This screen concerns eight outcome-selected historical cases. No production candidate or formal qualification follows from a neutral identifier or an empty body."))


if __name__=="__main__":print(verify())
