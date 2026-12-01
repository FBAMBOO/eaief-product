"""Numbered catalog E3 candidate. Retain E2 scope, snapshot, abstention and result budget."""
from functools import lru_cache
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "e2"))
from engine_v3 import Engine as Previous

# Contexts outside the published operating-unit field. The veto applies to
# qualifiers, never to the trusted caller, candidate IDs, or expected results.
OTHER_DOMAINS = (
    "internet, online, web and network computing technologies",
    "software programming and source code",
    "computer protocols and computer hardware",
    "species of plants, flowers and trees",
    "mailing address or postal code",
    "electricity and electrical equipment",
    "traffic accident and air crash",
    "printing paper and documents",
    "technical hardware or computer accessories",
    "statistics and geometry of an abstract graph",
    "virtual digital and online systems",
    "computer servers, network switches and data packets",
)
BOUNDARIES = frozenset("a an the at in on of by for to under via from near with per current active "
                       "either both and or my our that this find locate look show".split())
DOCUMENT_CONTEXT = BOUNDARIES | frozenset(
    "document record source entry evidence catalog object reference retrieve get lookup fetch display "
    "as labelled labeled named me us its exact exactly only published live cited provided known identifier".split()
)


class Engine(Previous):
    def __init__(self, scale, workdir, model_dir):
        super().__init__(scale, workdir, model_dir)
        self.types = json.loads((HERE / "types.json").read_text("utf8"))
        self.compacts = {name.replace(" ", "") for name, field in self.bound_names.items()
                         if " " in name and field == "unit"}
        self.other_domains = self.encoder.encode(OTHER_DOMAINS)

    @lru_cache(maxsize=512)
    def conflicting_qualifier(self, qualifier):
        vector = self.encoder.encode([qualifier])[0]
        return float(max(self.other_domains @ vector)) >= .38

    @lru_cache(maxsize=512)
    def descriptor(self, terms):
        bound, score, evidence = super().descriptor(terms)
        if bound == "id" and len(terms) >= 2 and terms[-1] == "id" and terms[-2] not in DOCUMENT_CONTEXT:
            return None, 0., "unbound identifier namespace"
        if terms and (not bound or bound == "unit"):
            for width in range(min(4, len(terms)), 1, -1):
                phrase = " ".join(terms[-width:])
                if phrase in self.types["operating_place"]:
                    return "unit", 1., "operating-place synset: " + phrase
        if bound == "unit" and len(terms) >= 2:
            # A known head ("branch", "site", etc.) does not establish that an
            # out-of-domain compound denotes an operating unit.
            if terms[-2] not in BOUNDARIES and self.conflicting_qualifier(terms[-2]):
                return None, 0., "conflicting location qualifier"
        if bound or not terms:
            return bound, score, evidence
        head = terms[-1]
        if head in self.types["operating_place"] and (len(terms) == 1 or terms[-2] in BOUNDARIES):
            return "unit", 1., "operating-place synset: " + head
        if head in self.compacts:
            return "unit", 1., "compact catalog term: " + head
        # A part is not automatically a business location. Require the first
        # sense to be physically part of premises AND independent schema agreement.
        if head in self.types["part"]:
            field, confidence, _ = self.encoder.field(head)
            if field == "unit" and confidence >= .40:
                return field, confidence, "premises part: " + head
        if len(terms) >= 2 and terms[-2] in self.types["function"] and head in self.types["head"]:
            phrase = " ".join(terms[-2:])
            vec = self.encoder.encode([phrase])[0]
            similarities = {k: float((v @ vec).max()) for k, v in self.encoder.vectors.items()}
            location = similarities.pop("unit")
            if location >= .34 and max(similarities.values()) - location <= .055:
                return "unit", round(location, 6), "operating function + location sense: " + phrase
        return None, score, evidence
