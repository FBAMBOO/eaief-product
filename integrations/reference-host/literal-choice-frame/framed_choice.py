"""Lossless length-framed representation of authorized records and a structured choice."""
import json
import unicodedata


def _escaped(text):
    parts=[]
    for char in text:
        if char=="~":
            parts.append("~~")
        elif char in "<>" or (char!="\n" and unicodedata.category(char) in ("Cc","Cf","Zl","Zp")):
            parts.append("~"+format(ord(char),"x")+";")
        else:
            parts.append(char)
    return "".join(parts)


def _frame(tag,value):
    text=_escaped(value)
    return tag+str(len(text.encode("utf-8")))+":"+text+"\n"


def framed_prompt(question,records,options):
    frames=[]
    for line in records:
        try:
            record=json.loads(line)
        except ValueError:
            record=None
        if isinstance(record,dict) and isinstance(record.get("text"),str):
            body=record.pop("text")
            metadata=json.dumps(record,ensure_ascii=False,sort_keys=True,separators=(",",":"))
            # The source service emits canonical object lines. Preserve alternate serializations verbatim.
            canonical=dict(record,text=body)
            if json.dumps(canonical,ensure_ascii=False,sort_keys=True,separators=(",",":"))==line:
                frames.extend((_frame("M",metadata),_frame("T",body)))
                continue
        frames.append(_frame("R",line))
    frames.append(_frame("Q",question))
    frames.extend(_frame(label,option) for label,option in zip("ABC",options))
    return ("<|im_start|>system\nCheck evidence, authority and prerequisites. Letter only.<|im_end|>"
            "\n<|im_start|>user\nRecords (metadata M, text T), question Q, options A/B/C:\n"
            +"".join(frames)+"<|im_end|>\n<|im_start|>assistant\nThe best answer is ")
