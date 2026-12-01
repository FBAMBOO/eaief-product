"""Final candidate requires a named, independently typed catalog field before returning a business row."""
import json
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from engine import FIELDS
from engine_v2 import Engine as Second


class Engine(Second):
    def __init__(self,scale,workdir,model_dir):
        super().__init__(scale,workdir,model_dir)
        root=Path(__file__).parent
        self.noun_classes=json.loads((root/"lexicon/noun-classes.json").read_text("utf8"))
        schema=json.loads((root/"catalog_schema.json").read_text("utf8"))
        names=defaultdict(set)
        for key in FIELDS:
            for phrase in [key,schema[key]["label"],*schema[key]["descriptions"]]:
                names[phrase].add(key)
        self.bound_names={name:next(iter(keys)) for name,keys in names.items() if len(keys)==1}

    @lru_cache(maxsize=512)
    def descriptor(self,terms):
        if not terms:return None,0.,""
        for n in range(min(4,len(terms)),0,-1):
            phrase=" ".join(terms[-n:])
            if phrase in self.bound_names:
                return self.bound_names[phrase],1.,phrase
            if phrase in self.places:
                return "unit",1.,phrase
        noun=terms[-1]
        field,score,_=self.encoder.field(noun)
        if field=="unit" and noun in self.noun_classes:
            return field,score,noun
        # Embedding similarity alone does not establish which catalog key this number denotes.
        return None,score,noun
