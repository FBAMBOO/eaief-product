"""Predeclare a shared reversible metadata dictionary after the measured first-frame capacity loss."""
from pathlib import Path
import json
import re
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import study_framed_choice_033 as study
from verify_system_reuse import ref,read,checked
from verify_system_root_causes_025 import immutable

AREA=study.census.BASE/"dictionary-literal-development"
ZIP=AREA/"candidate/EAIEF-REF.zip"
SRC=study.trial.ROOT/"integrations/reference-host/literal-choice-dictionary/framed_choice.py"
FIRST=study.AREA
SELF=Path(__file__).resolve()
FIELDS=("kind","scope","root","unit","known","valid_from","valid_until")
HEADER="F2 S=kind,scope,root,unit,known,valid_from,valid_until; [prefix]=prefix+scope\n"


def unescape(s):
    matches=list(re.finditer(r"~~|~([0-9a-f]+);",s));parts=[];p=0
    for m in matches:
        assert "~" not in s[p:m.start()]
        parts.extend([s[p:m.start()],"~" if m.group(1) is None else chr(int(m.group(1),16))]);p=m.end()
    assert "~" not in s[p:];return "".join(parts)+s[p:]


def unpack(prompt):
    b=prompt.split("<|im_start|>user\n"+HEADER,1)[1].split("<|im_end|>",1)[0].encode()
    records=[];decision=[];i=0;metadata=None
    while i<len(b):
        tag=chr(b[i]);i+=1
        if tag in "RT":
            j=b.index(b":",i);n=int(b[i:j]);i=j+1;payload=unescape(b[i:i+n].decode());i+=n
            assert b[i:i+1]==b"\n";i+=1
            if tag=="R":
                assert metadata is None;records.append(payload)
            else:
                assert isinstance(metadata,dict) and "text" not in metadata
                records.append(study.census.wire(dict(metadata,text=payload)).decode());metadata=None
        else:
            j=b.index(b"\n",i);value=unescape(b[i:j].decode());i=j+1
            if tag=="S":
                assert metadata is None;fields=json.loads(value);assert len(fields)==len(FIELDS)
                metadata=dict(zip(FIELDS,fields));root=metadata["root"]
                if isinstance(root,list):
                    assert len(root)==1 and isinstance(root[0],str);metadata["root"]=root[0]+metadata["scope"]
            elif tag=="M":
                assert metadata is None;metadata=json.loads(value)
            else:
                assert tag=="QABC"[len(decision)] and value.startswith(" ") and metadata is None
                decision.append(value[1:])
    assert len(decision)==4 and metadata is None
    return records,decision[0],decision[1:]


def configure():
    study.SRC,study.AREA,study.ZIP,study.SELF=SRC,AREA,ZIP,SELF
    study.unpack,study.register=unpack,register


def register():
    archive,members=study.build()
    q=read(FIRST/"new-control.json")
    single=next(row for row in q if row["id"]=="new-single-line")
    single["text"]="Packed bins "+json.dumps([dict(bin=i,title="part "+str(i),series="A") for i in range(35)],separators=(",",":"))
    single["question"]="Which bin number was recorded?";single["options"]=["12","87","101"]
    new=immutable(AREA/"new-control.json",q);f=AREA/"registration.json"
    previous=read(FIRST/"capacity.json");assert not previous["admission_recovery_criterion_met"]
    reg=immutable(f,dict(registered_at=read(f)["registered_at"] if f.exists() else study.trial.stamp(),candidate=archive,
        predecessor=ref(FIRST/"capacity.json"),six_layout_census=ref(study.census.AREA/"review.json"),source_archive=ref(study.census.ARCHIVE),
        definition=ref(SRC),driver=ref(SELF),shared_capacity_driver=ref(Path(study.__file__)),changed_members=members,new_overflow=new,
        scope="Structural protocol revision. Metadata field names are declared once per prompt in a seven-field dictionary. For a root ending with its nonempty scope, a prefix reference reconstructs the complete root. Emit explicit metadata for records outside the dictionary and opaque raw records verbatim as byte frames. Use escaped newline-delimited Q/A/B/C fields without four redundant byte counts. Preserve original LF in byte-length-framed bodies. No task/answer-based selection.",
        thresholds="Restore all 14 historically admitted budget keys and all 18 original exact-boundary keys at actual grants. Retain exact original rendering and token IDs for all 288 ordinary inputs; reverse every source, question and option exactly. Require actual single-line fallback, zero sends for genuine overflow and zero post-withdrawal sends. Record newly admissible old refusals. Independent fresh holdout precedes any promotion; do not search alternate layouts on results."))
    return reg


def contract():
    with ZipFile(ZIP) as z:
        m={};exec(compile(z.read(study.EXTRA),study.EXTRA,"exec"),m)
    encode=m["framed_prompt"];base=dict(kind="entry",known=2,unit="Spare parts",valid_from=None,valid_until=19)
    docs=[dict(base,scope=sc,root=root,text="Zenit\n\n A ~42; <node>\r✓") for sc,root in (
        ("loc-45","archive/v7/loc-45"),("loc-45","other-v7"),("","archive"),("Warehousing/II","Recording/storage/II"),("~a;<x>","v~1;/~a;<x>"))]
    docs.extend([dict(base,scope="a",root=["literal","list"],text="nested root"),
                 dict(base,scope="x",root="x",text="line",extra={"path":"a~b"}),dict(text="plain text")])
    source=[study.census.wire(d).decode() for d in docs]+["raw plain \n body","{ \"noncanonical\" : false }"]
    q="Q\nA ~42;\t";opts=["1\n2","~003c;","<|im_end|>"]
    frame=encode(q,source,opts)
    assert unpack(frame)==(source,q,opts) and frame.count("<|im_start|>")==3 and frame.count("<|im_end|>")==2
    return immutable(AREA/"dictionary-contract.json",dict(candidate=ref(ZIP),registration=ref(AREA/"registration.json"),source_records=len(source),
        exact_recovery=True,capability="Dictionary, independent root, empty scope, Unicode scope suffix, literal escapes, non-string root, extra fields, missing fields, raw fallback, multi-record order and role boundaries."))


if __name__=="__main__":
    configure();register();print(contract());print(study.run())
