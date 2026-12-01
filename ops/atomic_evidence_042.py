"""Quote complete source rows that explicitly contain just the two identifiers in the question."""
import json
import re


TOKEN=re.compile(r"[\w]+(?:[-./#][\w]+)*")
ROW=re.compile(r"^\s*([^{}\[\]\t|:]{2,80}?)(?:\s*:\s*|\s+)([\[{].*)$")
PHRASE=re.compile(r"\b(?:a|an|the)\s+([a-z]+(?:[ -]+[a-z]+){0,5}?)(?=\s+(?:for|of|on|at|in|with|from|by|to|is|was|will|shall|has|had)\b|[.,;:?!]|$)",re.I)


def identifiers(text):
    return [w for w in TOKEN.findall(text) if any(c.isdigit() for c in w) and any(c.isalpha() for c in w)]


def literal(value):
    return json.dumps(value,ensure_ascii=False).replace("<","\\u003c").replace(">","\\u003e")


def pair_field(row):
    if not isinstance(row,dict) or any(isinstance(x,dict) for x in row.values()):return None
    groups=[(k,x) for k,x in row.items() if isinstance(x,list)]
    if len(groups)!=1:return None
    field,pair=groups[0]
    if len(pair)!=2 or not all(isinstance(x,str) and identifiers(x)==[x] for x in pair) or pair[0]==pair[1]:return None
    if any(identifiers(v) for k,v in row.items() if k!=field and isinstance(v,str)):return None
    return field,pair


def unique_map(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError("duplicate source key")
        result[key]=value
    return result


def _source_rows(document):
    result=[]
    for number,line in enumerate(document["text"].splitlines(),1):
        m=ROW.fullmatch(line)
        if not m:continue
        label=" ".join(m[1].split())
        try:row=json.loads(m[2],object_pairs_hook=unique_map)
        except (ValueError,RecursionError):row=None
        result.append((label,number,line,row,pair_field(row)))
    return result


def evidence_note(question,records):
    pair=list(dict.fromkeys(identifiers(question)))
    if len(pair)!=2:return ""
    # Require one identifiable label. Exclude quoted response literals from category matching.
    text=re.sub(r"""(?:"[^"\n]*"|'[^'\n]*')"""," ",question).casefold()
    sources=[]
    for number,raw in enumerate(records,1):
        try:doc=json.loads(raw,object_pairs_hook=unique_map)
        except (ValueError,RecursionError):return ""
        if not isinstance(doc,dict) or not isinstance(doc.get("text"),str) or not isinstance(doc.get("root"),str):return ""
        rows=_source_rows(doc);sources.append((number,doc["root"],rows))
    declared={label.casefold():label for _,_,rows in sources for label,_,_,_,shape in rows
              if shape and re.search(r"(?<!\w)"+re.escape(label.casefold())+r"(?!\w)",text)}
    if len(declared)>1:return ""
    if not declared:
        # A label absent from the document can be recognized only when the question supplies
        # a noun phrase containing both structural field names of a complete two-endpoint row.
        noun_phrases={" ".join(m[1].lower().split()) for m in PHRASE.finditer(text)}
        for _,_,rows in sources:
            for _,_,_,row,shape in rows:
                if not shape:continue
                array_field,_=shape
                for name,value in row.items():
                    if name==array_field or not isinstance(value,str):continue
                    for phrase in noun_phrases:
                        words=set(phrase.split())
                        if array_field.lower() in words and phrase.split()[-1]==name.lower():
                            declared[phrase]=phrase
    if len(declared)!=1:return ""
    normalized,label=next(iter(declared.items()))
    if not any(rows for _,_,rows in sources):return ""
    matched=[];locations=[]
    for number,root,rows in sources:
        if any(category.casefold()==normalized and shape is None for category,_,_,_,shape in rows):return ""
        if not any(shape for _,_,_,_,shape in rows):continue
        locations.append(f"document {number} ({literal(root)})")
        for category,line,original,_,shape in rows:
            if category.casefold()!=normalized:continue
            if set(shape[1])==set(pair):
                matched.append(f"Document {number} ({literal(root)}), line {line}: "+literal(original))
    if not locations:return ""
    subject=literal(pair[0])+" and "+literal(pair[1])
    if matched:
        return "Source evidence for "+subject+" under "+literal(label)+":\n"+"\n".join(matched)
    return "No complete "+literal(label)+" row names both "+subject+" in the supplied text of "+", ".join(locations)+"."


def install(choices):
    original=choices.fit_choice_prompt
    def with_evidence(question,records,options,tokenize,available):
        prompt,info=original(question,records,options,tokenize,available)
        head,divider,tail=prompt.rpartition("\nOptions:\n")
        if not divider:return prompt,info
        note=evidence_note(question,records)
        if not note:return prompt,info
        result=head+"\n"+note+divider+tail
        count=len(tokenize(result))
        return (result,dict(info,evidence_note_tokens=count)) if count<=available else (prompt,info)
    choices.fit_choice_prompt=with_evidence
