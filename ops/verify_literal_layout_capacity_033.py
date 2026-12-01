"""Measure actual token IDs and native byte fidelity of all six existing 033 layouts."""
from collections import Counter,defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import file_digest,sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from zipfile import ZipFile
import zlib

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_native_context_slot_033 as slot
from verify_system_budget_seal_029 import TOKENIZER,MODEL
from verify_system_native_render_bytes import decode,vocabulary
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable
from system_choice_operations_025 import trial

BASE=slot.BASE;AREA=BASE/"literal-layout-capacity"
ARCHIVE=BASE.parent/"release-033/candidate/EAIEF-REF.zip"
LAYOUTS=(("full",{}),("compact",{"compact":True}),("json_full",{"expand":False}),("json_compact",{"expand":False,"compact":True}),
         ("sectioned_full",{"sectioned":True}),("sectioned_compact",{"sectioned":True,"compact":True}))
FIELDS=("kind","known","root","scope","text","unit","valid_from","valid_until")


def wire(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
def digest(data):return sha256(data).hexdigest()


def inputs():
    seal=read(BASE/"gate/end.json");metadata=read(checked(read(checked(seal["registration"]))["public_metadata"]))
    for mode,run in seal["regimes"].items():
        for pin in run["rows"]:
            with closing(sqlite3.connect(checked(pin).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                for task,arm,seed,blob,h in db.execute("select task,variant,seed,raw,sha256 from cells order by task,variant,seed"):
                    assert digest(blob)==h;row=json.loads(blob)
                    question=metadata[task]["prompt"]+" Choose the outcome consistent with this request and the scoped records."
                    yield "original_"+mode,[task,arm,seed],h,question,row["evidence"],row["options"],1022,row["prompt"],row["receipt"]
    for pin in read(BASE/"budget/end.json")["raw"]:
        row=read(checked(pin));grant=row["grant"];text=row["prompt"]
        question=json.JSONDecoder().raw_decode(text.split("Question:\n",1)[1])[0]
        if "id" in row:
            group="budget_boundary";key=[row["id"]];receipt=next(iter(row["initial"]["receiver"]),None)
        else:
            group="budget_ordinary" if row["variant"]=="D_full" else "budget_long" if row["budget"]==1024 else "budget_960"
            key=[row["task"],row["variant"],row["seed"],row["budget"]];receipt=row["receipt"]
        yield group,key,pin["sha256"],question,row["documents"],grant["choice_options"],grant["token_budget"]-grant["output_cap"],text,receipt
    prior=read(slot.AREA/"registration.json")
    for (name,k,seed),r in slot.archived(prior["sources"]).items():
        if name!="budget":
            yield "blind_"+name,[k,seed],r["pin"],r["question"],r["docs"],r["grant"]["choice_options"],1022,r["prompt"],r["receipt"]


def setup():
    records={};prompts={}
    with ZipFile(ARCHIVE) as z:
        member="src/eaief/context/choices.py";render={}
        exec(compile(z.read(member),member,"exec"),render)
    for group,key,old,question,docs,choices,available,actual,receipt in inputs():
        ident=tuple([group]+key)
        assert ident not in records
        lines=[wire({k:doc[k] for k in FIELDS}).decode() for doc in docs]
        references={}
        for layout,kwargs in LAYOUTS:
            text=render["choice_prompt"](question,lines,choices,**kwargs);h=digest(text.encode())
            assert prompts.setdefault(h,text)==text
            references[layout]=h
        saved=digest(actual.encode());assert saved in references.values()
        records[ident]=dict(group=group,key=key,original_raw=old,source_sha256=[digest(doc["text"].encode()) for doc in docs],
            document_projection_sha256=digest(wire(lines)),question_sha256=digest(question.encode()),options_sha256=digest(wire(choices)),
            actual_preexisting_prompt=saved,actual_preexisting_tokens=digest(wire(receipt["body"]["prompt"])) if receipt else None,
            originally_sent=bool(receipt),available=available,layouts=references)
    assert len(records)==327 and len(prompts)>100
    return records,prompts


def measure(record):
    sha,prompt,mode=record
    args=[str(TOKENIZER),"-m",str(MODEL),"--stdin","--ids","--no-bos"]
    if mode=="literal":args.append("--no-escape")
    output=subprocess.run(args,input=prompt.encode(),capture_output=True,timeout=60,check=True).stdout
    ids=json.loads(output)
    assert ids and all(type(v) is int for v in ids)
    packed=wire(ids)
    return sha,mode,len(ids),digest(packed),zlib.compress(packed)


def run():
    AREA.mkdir(parents=True,exist_ok=True);records,prompts=setup();reg=AREA/"registration.json"
    runtime_descriptor=Path(__file__).resolve().parents[1]/".runtime/verified/E3/supply/evidence/native/release-sources.json"
    approved={r["path"]:r["sha256"] for r in read(runtime_descriptor)["llama"]["exe_files"]}
    with TOKENIZER.open("rb") as f:tokenizer_hash=file_digest(f,"sha256").hexdigest()
    with MODEL.open("rb") as f:model_hash=file_digest(f,"sha256").hexdigest()
    assert tokenizer_hash==approved[TOKENIZER.name] and model_hash==read(slot.AREA/"registration.json")["weights"]
    immutable(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else trial.stamp(),program=ref(Path(__file__)),
        archive=ref(ARCHIVE),original=ref(BASE/"gate/end.json"),budget=ref(BASE/"budget/end.json"),
        boundary=ref(slot.AREA/"independent-review.json"),tokenizer_sha256=tokenizer_hash,model_sha256=model_hash,
        runtime=ref(runtime_descriptor),utf8_decoder=ref(Path(sys.modules[decode.__module__].__file__)),source_reader=ref(Path(slot.__file__)),
        input_keys=327,unique_strings=len(prompts),layouts=[l for l,_ in LAYOUTS],modes=["default","literal"],
        protocol="Invoke verified native tokenizer with --stdin --ids --no-bos on each distinct byte string with and without --no-escape. Compare ID vectors, replay returned IDs against GGUF byte vocabulary and compute feasible lossless layouts for the actual grant and a uniform 1022 input ceiling. No model inference or policy changes."))
    cache=AREA/"native-ids.sqlite"
    with closing(sqlite3.connect(cache)) as db:
        db.execute("create table if not exists prompts(sha text primary key, prompt text not null)")
        db.execute("create table if not exists vectors(sha text,mode text,n integer,ids_sha text,ids_z blob,primary key(sha,mode))")
        with db:db.executemany("insert or ignore into prompts values(?,?)",prompts.items())
        assert dict(db.execute("select sha,prompt from prompts"))==prompts
        known=set(db.execute("select sha,mode from vectors"))
        todo=[(h,text,mode) for h,text in prompts.items() for mode in ("default","literal") if (h,mode) not in known]
        with ThreadPoolExecutor(max_workers=3) as pool:
            for r in pool.map(measure,todo):
                with db:db.execute("insert into vectors values(?,?,?,?,?)",r)
    vocab=vocabulary(MODEL);values={}
    with closing(sqlite3.connect(cache.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        for h,mode,n,ids_hash,packed in db.execute("select * from vectors"):
            raw=zlib.decompress(packed);ids=json.loads(raw)
            assert digest(raw)==ids_hash and len(ids)==n
            decoded=decode(ids,vocab);faithful=decoded==prompts[h].encode()
            if mode=="literal":assert faithful
            values[h,mode]=dict(count=n,ids_sha256=ids_hash,exact_render_utf8=faithful,native_utf8_sha256=digest(decoded))
    assert len(values)==len(prompts)*2
    stats=defaultdict(Counter);layout_stats=defaultdict(lambda:defaultdict(Counter));rows=[]
    for rec in records.values():
        ref_layout=rec["layouts"];g=rec["group"];s=stats[g]
        raw=rec["actual_preexisting_prompt"];counted=values[raw,"default"]
        if rec["originally_sent"]:assert counted["ids_sha256"]==rec["actual_preexisting_tokens"]
        pairs={name:{mode:values[h,mode] for mode in ("default","literal")} for name,h in ref_layout.items()}
        allowed={}
        for mode in ("default","literal"):
            for desc,limit in (("actual",rec["available"]),("1022",1022)):
                allowed[mode+"_"+desc]=[k for k,x in pairs.items() if x[mode]["count"]<=limit]
        default=allowed["default_actual"]
        assert bool(default)==rec["originally_sent"]
        assert raw==ref_layout[default[0] if default else "full"]
        delta=values[raw,"default"]["ids_sha256"]!=values[raw,"literal"]["ids_sha256"]
        s.update(keys=1,old_prompt_ids_changed=int(delta),any_layout_ids_changed=int(any(x["default"]["ids_sha256"]!=x["literal"]["ids_sha256"] for x in pairs.values())),
                 literal_all_six_exact_utf8=int(all(x["literal"]["exact_render_utf8"] for x in pairs.values())),
                 original_feasible_at_actual=int(bool(default)),literal_feasible_at_actual=int(bool(allowed["literal_actual"])),
                 original_feasible_at_1022=int(bool(allowed["default_1022"])),literal_feasible_at_1022=int(bool(allowed["literal_1022"])),
                 lost_at_1022=int(bool(allowed["default_1022"]) and not allowed["literal_1022"]),gained_at_1022=int(not allowed["default_1022"] and bool(allowed["literal_1022"])))
        for lay,x in pairs.items():
            layout_stats[g][lay].update(keys=1,ids_changed=int(x["default"]["ids_sha256"]!=x["literal"]["ids_sha256"]),
                default_faithful=int(x["default"]["exact_render_utf8"]),literal_faithful=int(x["literal"]["exact_render_utf8"]),
                default_fits_1022=int(x["default"]["count"]<=1022),literal_fits_1022=int(x["literal"]["count"]<=1022))
        rows.append(dict(rec,measurements=pairs,available_layouts=allowed))
    return immutable(AREA/"review.json",dict(registration=ref(reg),native_vectors=ref(cache),inputs=len(records),unique_strings=len(prompts),
        native_tokenizer_invocations_in_completed_census=len(values),groups=stats,layout_counts=layout_stats,rows=rows,
        scope="327 input keys; option rotations and budget conditions remain individual keys. This census evaluates exact UTF-8 and admission under six existing layouts. It does not execute completions or substitute the 1022 comparison ceiling for a smaller actual grant."))


if __name__=="__main__":print(run())
