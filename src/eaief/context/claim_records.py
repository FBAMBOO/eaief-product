"""Read a source row using the format declared by its current authority."""
import csv
import json
import re
from string import Formatter


def unique_fields(pairs):
    result={}
    for name,value in pairs:
        if name in result:
            raise ValueError("Duplicate field")
        result[name]=value
    return result


def reject_constant(value):
    raise ValueError("Non-finite JSON number")


def field(row,selector):
    if not selector.startswith("/"):
        return row.get(selector)
    value=row
    for token in selector[1:].split("/"):
        if re.search(r"~(?![01])",token):
            raise ValueError("Invalid JSON Pointer escape")
        key=token.replace("~1","/").replace("~0","~")
        if isinstance(value,dict):
            value=value[key]
        elif isinstance(value,list) and re.fullmatch(r"0|[1-9][0-9]{0,9}",key):
            value=value[int(key)]
        else:
            raise ValueError("Pointer has no such location")
    return value


def endpoints(row,selectors):
    if len(selectors)==1:
        return field(row,selectors[0])
    if all(s.startswith("/") for s in selectors):
        prefix=[]
        for left,right in zip(*(s[1:].split("/") for s in selectors)):
            if left!=right:
                parent=field(row,"/"+"/".join(prefix)) if prefix else row
                if isinstance(parent,list) and len(parent)!=2:
                    raise ValueError("A subject collection must contain exactly two endpoints")
                break
            prefix.append(left)
    return [field(row,k) for k in selectors]


def strings(values):
    return isinstance(values,list) and len(values)<=32 and all(
        isinstance(v,str) and 0<len(v)<=384 and not any(c in v for c in "\r\n") for v in values)


def pattern(template,fields):
    if not isinstance(template,str) or not 0<len(template)<=384:
        raise ValueError("Invalid source template")
    pieces=[]
    slots=set()
    for literal,name,spec,conversion in Formatter().parse(template):
        pieces.append(re.escape(literal))
        if name is not None:
            if name not in fields or spec or conversion or name in slots:
                raise ValueError("Unknown or repeated template slot")
            pieces.append("(?P<"+name+">"+fields[name]+")")
            slots.add(name)
    return re.compile("".join(pieces))


class RecordFormat:
    def __init__(self,claim):
        config=claim["source_format"]
        if not isinstance(config,dict):
            raise ValueError("Invalid source format")
        self.kind=config.get("kind")
        keys={"kind","metadata","draft_labels","withdrawal_labels"}
        if self.kind in ("csv","tsv"):
            keys.add("columns")
        elif self.kind=="template":
            keys.add("template")
        elif self.kind not in ("json","kv"):
            raise ValueError("Unrecognized source format")
        if set(config)!=keys or not all(strings(config[k]) for k in ("metadata","draft_labels","withdrawal_labels")):
            raise ValueError("Invalid source format declaration")
        labels=[claim["record_label"],*config["draft_labels"],*config["withdrawal_labels"]]
        if not strings(labels) or len(set(labels))!=len(labels):
            raise ValueError("Record categories must be distinct")
        self.categories={labels[0]:"final",**dict.fromkeys(config["draft_labels"],"draft"),
                         **dict.fromkeys(config["withdrawal_labels"],"withdrawn")}
        self.metadata=[pattern(t,{"hex":r"[0-9A-Fa-f]{1,64}","uint":r"[0-9]{1,20}"}) for t in config["metadata"]]
        self.columns=config.get("columns",[])
        if self.kind in ("csv","tsv") and (not strings(self.columns) or len(self.columns)<2
                or self.columns[0]!="label" or len(set(self.columns))!=len(self.columns)):
            raise ValueError("Expected distinct named columns with the category first")
        label="|".join(re.escape(k) for k in sorted(labels,key=len,reverse=True))
        if self.kind=="json":
            self.json_row=re.compile(r"(?P<label>"+label+r")(?:\s*[::]\s*|\s+)(?P<body>\{.*\})")
        if self.kind=="template":
            keys={*claim["endpoint_fields"],claim["finding_field"]}
            if "label" in keys or not all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}",k) for k in keys):
                raise ValueError("Literal templates require named scalar fields")
            slots={k:r"[\w./#~-]{1,128}" for k in keys}
            self.template=pattern(config["template"],{"label":label,**slots})
            if set(self.template.groupindex)!=keys|{"label"}:
                raise ValueError("Template omits a required field")

    def read(self,line):
        if not line.strip():
            return None
        text=line.strip()
        if self.kind=="json" and (m:=self.json_row.fullmatch(text)):
            label=m["label"]
            row=json.loads(m["body"],object_pairs_hook=unique_fields,parse_constant=reject_constant)
        elif self.kind in ("csv","tsv"):
            values=next(csv.reader([line],delimiter="," if self.kind=="csv" else "\t",strict=True))
            if values and values[0] in self.categories:
                if len(values)!=len(self.columns):
                    raise ValueError("Incorrect number of source columns")
                label=values[0]
                row=dict(zip(self.columns[1:],values[1:]))
            else:
                return self._metadata(text)
        elif self.kind=="kv" and text.partition("|")[0].strip() in self.categories:
            label,*columns=[v.strip() for v in text.split("|")]
            pairs=[]
            for value in columns:
                key,separator,item=value.partition("=")
                if not separator or not key.strip():
                    raise ValueError("Invalid named field")
                pairs.append((key.strip(),item.strip()))
            row=unique_fields(pairs)
        elif self.kind=="template" and (m:=self.template.fullmatch(text)):
            row=m.groupdict(); label=row.pop("label")
        else:
            return self._metadata(text)
        if self.kind!="json":
            for key in ("known_at","known_from","known_until","valid_from","valid_until"):
                if key in row and re.fullmatch(r"-?(0|[1-9][0-9]{0,17})",row[key]):
                    row[key]=int(row[key])
            for key in ("withdrawn","revoked","superseded","retracted"):
                if row.get(key) in ("true","false"):
                    row[key]=row[key]=="true"
        return self.categories[label],row

    def _metadata(self,text):
        if any(p.fullmatch(text) for p in self.metadata):
            return None
        raise ValueError("Unrecognized source row")
