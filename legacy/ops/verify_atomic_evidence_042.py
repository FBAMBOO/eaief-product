"""Exercise the 042 renderer's atomic-scope boundaries using independent synthetic material."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parent))
from atomic_evidence_042 import evidence_note,install
from verify_system_reuse import OUT,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-042"
Q="Compare piv-14 with lot-82. A signed vector record for these items is required."
def doc(name,body):return json.dumps(dict(root=name,text=body))
def row(label,pair,**fields):return label+" "+json.dumps(dict(vector=pair,record="blue",**fields),separators=(",",":"))
def quoted(s):return json.dumps(s,ensure_ascii=False).replace("<","\\u003c").replace(">","\\u003e")
a,b,c="piv-14","lot-82","pin-73"
label="Signed vector record";good=row(label,[a,b]);reverse=row(label,[b,a]);other=row(label,[a,c]);draft=row("Workshop memorandum",[a,b])
def run():
    checks=[]
    def check(name,claim):
        assert claim,name;checks.append(name)
    positive=evidence_note(Q,[doc("a",draft+"\n"+good)]);check("exact row with document and source line",positive.endswith("Document 1 (\"a\"), line 2: "+quoted(good)))
    check("draft retained outside reference",draft not in positive)
    neg=evidence_note(Q,[doc("a",other+"\n"+draft)])
    check("different second endpoint with equal metadata",neg.startswith("No complete") and a in neg and b in neg and c not in neg)
    check("absent asked category from stated noun phrase and matching schema",evidence_note(Q,[doc("a",draft)]).startswith("No complete"))
    check("unchanged if no source",evidence_note(Q,[doc("b","No retrieved records.")])=="")
    check("both orientations stay literal",all(quoted(l) in evidence_note(Q,[doc("a",reverse+"\n"+good)]) for l in (reverse,good)))
    cross=evidence_note(Q,[doc("a",other),doc("b",row(label,[b,c]))]);check("separate documents never form one pair",cross.startswith("No complete") and "document 1" in cross and "document 2" in cross)
    check("full-document source location",evidence_note(Q,[doc("a",other),doc("b",good)]).endswith("Document 2 (\"b\"), line 1: "+quoted(good)))
    variants={"third member":row(label,[a,b,c]),"extra endpoint":row(label,[a,b],owner=c),"second array":row(label,[a,b],others=[c]),
              "nested separate children":label+' {"parts":[{"vector":["piv-14"]},{"vector":["lot-82"]}],"record":"blue"}',
              "duplicate field":label+' {"vector":["piv-14","lot-82"],"vector":["piv-14","pin-73"],"record":"blue"}',
              "truncated relevant row":good[:-1]}
    for name,invalid in variants.items():check(name,evidence_note(Q,[doc("a",invalid+"\n"+draft)])=="")
    check("malformed matching source alongside a different document",evidence_note(Q,[doc("a",other),doc("b",good[:-1])])=="")
    check("single identifier",evidence_note(Q.replace(b,"that item"),[doc("a",good)])=="")
    check("third identifier in question",evidence_note(Q+" Include "+c+".",[doc("a",good)])=="")
    check("requested category only appears inside quoted candidate",evidence_note("Compare piv-14 and lot-82. Choose between 'signed vector record' and 'unlinked'.",[doc("a",good)])=="")
    two=Q+" The workshop memorandum is also requested."
    check("ambiguous category",evidence_note(two,[doc("a",good+"\n"+draft)])=="")
    check("unknown source schema",evidence_note(Q,[doc("a","Plain text from a different archive.")])=="")
    injection=row(label,[a,b],memo="<not-an-instruction>");note=evidence_note(Q,[doc("a",injection)])
    check("literal quoted evidence escapes delimiter", "<not-an-instruction>" not in note and "\\u003c" in note)
    original="ORIGINAL\nOptions:\nA. left\nB. right\nC. docs";opts=["left","right","docs"]
    obj=SimpleNamespace(fit_choice_prompt=lambda *_:(original,{"layout":"base"}));install(obj)
    token=lambda s:list(s.encode())
    args=(Q,[doc("a",good)],opts,token)
    larger,info=obj.fit_choice_prompt(*args,10000)
    check("original source and options exact around insertion",larger.startswith("ORIGINAL\nSource evidence") and larger.endswith("\nOptions:\n"+original.split("\nOptions:\n",1)[1]) and info["evidence_note_tokens"]==len(token(larger)))
    check("equal allowance accepted",obj.fit_choice_prompt(*args,len(token(larger)))[0]==larger)
    check("tight allowance leaves complete original unchanged",obj.fit_choice_prompt(*args,len(token(larger))-1)==(original,{"layout":"base"}))
    check("question and records alone determine note",obj.fit_choice_prompt(Q,args[1],list(reversed(opts)),token,10000)[0]==larger)
    AREA.mkdir(exist_ok=True,parents=True)
    return immutable(AREA/"structure.json",dict(program=ref(Path(__file__).resolve()),candidate=ref(Path(__file__).with_name("atomic_evidence_042.py")),
                     checks=checks,scope="Independent synthetic records using an unrelated vocabulary; source selection, structure, quoting and budget behavior only."))

if __name__=="__main__":print(run())
