"""Versioned reversible metadata dictionary and byte-framed source text for bounded choices."""
import json
import unicodedata


FIELDS=("kind","scope","root","unit","known","valid_from","valid_until")
HEADER="F2 S=kind,scope,root,unit,known,valid_from,valid_until; [prefix]=prefix+scope\n"


def _escape(text, multiline=False):
    parts=[]
    for char in text:
        if char=="~":
            parts.append("~~")
        elif char in "<>" or (not (multiline and char=="\n") and unicodedata.category(char) in ("Cc","Cf","Zl","Zp")):
            parts.append("~"+format(ord(char),"x")+";")
        else:
            parts.append(char)
    return "".join(parts)


def _json(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"))


def _body(tag,text):
    payload=_escape(text,multiline=True)
    return tag+str(len(payload.encode("utf-8")))+":"+payload+"\n"


def _source(line):
    try:
        record=json.loads(line)
    except ValueError:
        record=None
    if not isinstance(record,dict) or not isinstance(record.get("text"),str) or _json(record)!=line:
        return _body("R",line)
    text=record.pop("text")
    if record.keys()==set(FIELDS) and isinstance(record["root"],str) and isinstance(record["scope"],str):
        values=[record[k] for k in FIELDS]
        scope=record["scope"]
        if scope and record["root"].endswith(scope):
            values[2]=[record["root"][:-len(scope)]]
        metadata="S"+_escape(_json(values))
    else:
        metadata="M"+_escape(_json(record))
    return metadata+"\n"+_body("T",text)


def framed_prompt(question,records,options):
    fields="".join(_source(line) for line in records)
    decision="".join(k+" "+_escape(value)+"\n" for k,value in zip("QABC",[question,*options]))
    return ("<|im_start|>system\nCheck evidence, authority and prerequisites. Letter only.<|im_end|>"
            "\n<|im_start|>user\n"+HEADER+fields+decision
            +"<|im_end|>\n<|im_start|>assistant\nThe best answer is ")
