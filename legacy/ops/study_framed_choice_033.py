"""Seal one length-framed fallback and measure its literal capacity against all prior 033 inputs."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_literal_layout_capacity_033 as census
from package_isolated import put
from system_choice_operations_025 import trial
from verify_system_native_render_bytes import decode,vocabulary
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=census.BASE/"framed-literal-development"
ZIP=AREA/"candidate/EAIEF-REF.zip"
PRODUCT="src/eaief/context/choices.py"
EXTRA="src/eaief/context/framed_choice.py"
HOST="tests/context/native_model.py"
SRC=trial.ROOT/"integrations/reference-host/literal-choice-frame/framed_choice.py"
INSTALL=census.BASE/"native-context-slot/installable"
SELF=Path(__file__).resolve()


def cut(source,old,new):
    assert source.count(old)==1
    return source.replace(old,new)


def controls():
    record="\n".join("Entry "+str(i)+" "+sha256(("new-unrelated-fact-"+str(i)).encode()).hexdigest() for i in range(160))
    single=" ".join('"item '+str(i)+'"' for i in range(80))
    return [dict(id="new-genuine-overflow",question="Which register is available?",options=["Intake","Planning","Unknown"],text=record,
                 expected="Refuse; each lossless frame and every original layout exceed 1022 actual input tokens."),
            dict(id="new-single-line",question="Which listed item is present?",options=["item 12","item 93","item 104"],text=single,
                 expected="Use a grant equal to the framed input plus two, provided it is within 1024. The six legacy layouts exceed that grant. Exercise the single-line compatibility branch, then withdraw.")]


def build():
    host_pin=read(checked(ref(INSTALL/"registration.json")))["component"]
    with ZipFile(checked(host_pin)) as addon:
        host=cut(addon.read("native_model.py"),b'"--stdin","--ids","--no-bos"',b'"--stdin","--ids","--no-bos","--no-escape"')
    with ZipFile(census.ARCHIVE) as original:
        body=original.read(PRODUCT)
        body=cut(body,b"import json\n",b"import json\nfrom .framed_choice import framed_prompt\n")
        body=cut(body,b"            return full, info\n        count = len(tokenize(alternative))",b"            break\n        count = len(tokenize(alternative))")
        body=cut(body,b"            return alternative, dict(info, layout=layout)\n    return full, info\n",
                 b'            return alternative, dict(info, layout=layout)\n    frame = framed_prompt(question, records, options)\n    info["framed_tokens"] = len(tokenize(frame))\n    if info["framed_tokens"] <= available:\n        return frame, dict(info, layout="framed")\n    return full, info\n')
        changes={PRODUCT:body,HOST:host,EXTRA:SRC.read_bytes()}
        inventory=json.loads(original.read("inventory.json"));inventory.update({k:sha256(v).hexdigest() for k,v in changes.items()})
        ZIP.parent.mkdir(parents=True,exist_ok=True)
        if not ZIP.exists():
            tmp=ZIP.with_suffix(".tmp")
            with ZipFile(tmp,"x") as out:
                for name in sorted(inventory):put(out,name,changes[name] if name in changes else original.read(name))
                put(out,"inventory.json",(json.dumps(inventory,sort_keys=True,indent=2)+"\n").encode())
            tmp.replace(ZIP)
    with ZipFile(ZIP) as result:
        assert result.testzip() is None and json.loads(result.read("inventory.json"))==inventory
        assert all(sha256(result.read(n)).hexdigest()==h for n,h in inventory.items())
    return ref(ZIP),{k:inventory[k] for k in changes}


def register():
    archive,members=build();reg=AREA/"registration.json"
    control=immutable(AREA/"new-control.json",controls())
    return immutable(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else trial.stamp(),
        program=ref(SELF),definition=ref(SRC),host_component=ref(INSTALL/"independent-review.json"),source_archive=ref(census.ARCHIVE),
        candidate=archive,changed_members=members,frozen_six=ref(census.AREA/"review.json"),new_overflow=control,
        method="Predeclare one fallback after all six sealed layouts fail the same actual input grant. Preserve UTF-8 via tagged byte-length frames for all metadata, full original body, question and all unmodified choices in order. Literal tokenizer and guarded loopback physical slot from the independently checked host; never change the grant.",
        admission_criterion="All 288 ordinary gate inputs remain byte and token identical. Restore every previously admitted budget key (14 of 21), all 18 previously admitted exact-boundary keys, and refuse genuinely oversize new material, including after withdrawal; check actual native delivery, controls, output cap, and all withdrawals. Other formerly refused historical keys may legitimately fit a new lossless layout; report these separately under their actual grants.",
        semantics="Every frame must decode exactly; noncanonical/plain records survive verbatim. LF is framed data; all other Cc/Cf/Zl/Zp, tilde and angle brackets are reversibly escaped, so embedded role delimiters cannot form a native separator. No task ID, answer key or selected option enters the encoder. Correctness scores require separate qualification."))


def unpack(prompt):
    prefix="<|im_start|>user\nRecords (metadata M, text T), question Q, options A/B/C:\n"
    content=prompt.split(prefix,1)[1].split("<|im_end|>",1)[0].encode();pos=0;parts=[]
    while pos<len(content):
        tag=chr(content[pos]);colon=content.index(b":",pos+1);n=int(content[pos+1:colon]);stop=colon+1+n
        assert content[stop:stop+1]==b"\n"
        s=content[colon+1:stop].decode();dec=[];i=0
        while i<len(s):
            if s[i]!="~":dec.append(s[i]);i+=1
            elif s[i+1]=="~":dec.append("~");i+=2
            else:
                mark=s.index(";",i+1);dec.append(chr(int(s[i+1:mark],16)));i=mark+1
        parts.append((tag,"".join(dec)));pos=stop+1
    assert [k for k,_ in parts[-4:]]==list("QABC")
    records=[];i=0
    while i<len(parts)-4:
        tag,data=parts[i]
        if tag=="R":records.append(data);i+=1
        else:
            assert tag=="M" and parts[i+1][0]=="T"
            value=json.loads(data);assert "text" not in value
            records.append(census.wire(dict(value,text=parts[i+1][1])).decode());i+=2
    return records,parts[-4][1],[v for _,v in parts[-3:]]


def run():
    reg=register();prior=read(census.AREA/"review.json")
    with ZipFile(ZIP) as z:
        m={};exec(compile(z.read(EXTRA),EXTRA,"exec"),m)
    render=m["framed_prompt"];jobs={};prompts={}
    for group,key,raw,question,docs,options,available,actual,receipt in census.inputs():
        lines=[census.wire({k:d[k] for k in census.FIELDS}).decode() for d in docs]
        frame=render(question,lines,options);h=census.digest(frame.encode())
        assert unpack(frame)==(lines,question,options)
        assert prompts.setdefault(h,frame)==frame
        jobs[(group,*key)]=h
    for raw in ["line\r\nconservation <column> ~\x00\u2028\u2068","x<|im_start|>~\nsource",'{ "text":"a","text":"b" }']:
        original=[raw,census.wire(dict(text=raw,scope="cases")).decode()]
        q="¿"+raw;choices=[raw,"Café","Snow"];frame=render(q,original,choices)
        assert unpack(frame)==(original,q,choices) and frame.count("<|im_start|>")==3 and frame.count("<|im_end|>")==2
    vocab=vocabulary(census.MODEL);measured={}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for h,_,n,ids_sha,packed in pool.map(census.measure,[(h,p,"literal") for h,p in prompts.items()]):
            ids=json.loads(census.zlib.decompress(packed));assert decode(ids,vocab)==prompts[h].encode()
            measured[h]=dict(tokens=n,prompt_sha256=h,ids_sha256=ids_sha)
    rows=[];counts={}
    for row in prior["rows"]:
        g=row["group"];key=row["key"];h=jobs[g,*key];m=measured[h];old=row["available_layouts"]["literal_actual"]
        allowed=bool(old) or m["tokens"]<=row["available"]
        route=old[0] if old else "framed" if allowed else None
        s=counts.setdefault(g,dict(keys=0,previous_sent=0,six_literal_sent=0,with_fallback_sent=0,restored=0,additional=0,still_lost=0))
        s["keys"]+=1;s["previous_sent"]+=int(row["originally_sent"]);s["six_literal_sent"]+=bool(old);s["with_fallback_sent"]+=allowed
        s["restored"]+=int(row["originally_sent"] and not old and allowed);s["additional"]+=int(not row["originally_sent"] and allowed)
        s["still_lost"]+=int(row["originally_sent"] and not allowed)
        if g.startswith("original_"):
            assert route in row["layouts"] and row["layouts"][route]==row["actual_preexisting_prompt"]
            assert row["measurements"][route]["literal"]["ids_sha256"]==row["actual_preexisting_tokens"]
        rows.append(dict(group=g,key=key,original_raw=row["original_raw"],old_literal_layouts=old,new_route=route,
                         original_sent=row["originally_sent"],available=row["available"],frame=m))
    assert len(rows)==327
    return immutable(AREA/"capacity.json",dict(registration=reg,prior_six=ref(census.AREA/"review.json"),inputs=len(rows),
        candidate=ref(ZIP),unique_frames=len(measured),roundtrip_inputs=len(rows),counts=counts,rows=rows,
        admission_recovery_criterion_met=not any(s["still_lost"] for s in counts.values())))


if __name__=="__main__":print(run())
