"""Second preregistered candidate. Inherits the first candidate's scoped index, epoch, and result budget."""
from __future__ import annotations
import json
import re
from functools import lru_cache
from pathlib import Path
from engine import Engine as First, FIELDS, MARKERS, Reference


class Engine(First):
    def __init__(self,scale,workdir,model_dir):
        super().__init__(scale,workdir,model_dir)
        self.places=json.loads((Path(__file__).parent/"lexicon/place-nouns.json").read_text("utf8"))

    @lru_cache(maxsize=512)
    def descriptor(self,terms):
        if not terms:return None,0.,""
        # Canonical schema fields are authoritative. Compound WordNet lemmas take precedence over
        # last-word similarity; no classification derives from the numerical identifier or expected row.
        if terms[-1] in FIELDS:
            return terms[-1],1.,terms[-1]
        for n in range(min(4,len(terms)),0,-1):
            phrase=" ".join(terms[-n:])
            if phrase in self.places:
                return "unit",1.,phrase
        field,score,margin=self.encoder.field(terms[-1])
        return field,score,terms[-1]

    def parse(self,text):
        digits=list(re.finditer("[0-9]+",text))
        if not 0<len(digits)<=8:
            return [],"reference_count"
        output=[];previous=0;last_kind=None
        for hit in digits:
            if len(hit.group())>17:return [],"range"
            prefix=text[previous:hit.start()]
            terms=re.findall("[a-z]+",prefix)
            if terms and terms[-1] in {"revision","rev","version","v"}:
                if int(hit.group())!=2:return [],"noncurrent"
                previous=hit.end()
                continue
            # Strip grammatical number/relation markers, leaving the entity noun phrase itself.
            while terms and terms[-1] in MARKERS|{"numbered","identified","labelled","labeled","called","named","indexed","as","by","is","equals"}:
                terms.pop()
            if terms and terms[-1] in ("and","or") and last_kind:
                field,score,phrase=last_kind,1.,"inherited_field"
            else:
                field,score,phrase=self.descriptor(tuple(terms[-4:]))
                # Also accept quantity-first references ("number 8 building"), but only with an
                # explicit recognized field or ontology noun immediately after the number.
                if field is None:
                    following=re.match(r"^[ \t-]+([a-z]+)\b",text[hit.end():])
                    if following and (following[1] in FIELDS or following[1] in self.places):
                        field,score,phrase=self.descriptor((following[1],))
            if field is None:return [],"unresolved_field"
            output.append(Reference(field,int(hit.group()),phrase,score))
            last_kind=field
            previous=hit.end()
        return output,"resolved" if output else "no_reference"
