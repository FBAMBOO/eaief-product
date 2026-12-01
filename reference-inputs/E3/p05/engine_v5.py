"""E3 second candidate: typed number grammar and dictionary-checked English number inflection."""
from functools import lru_cache
import json
import re

from engine_v4 import BOUNDARIES, DOCUMENT_CONTEXT, Engine as Fourth, HERE
from engine import MARKERS

LOGICAL = re.compile(
    r"\b(?:neither|nor|never|unless|except(?:ing)?|but|omit(?:ting)?|skip|ignore|minus|instead|"
    r"rather|exclude(?:d|s)?|excluding|without|apart\s+from|other\s+than|provided\s+that|if)\b"
    r"|\bno\s+(?!\.?\s*\d)|\bn(?:ot|'t)\b|[<>≠!]"
)
# The E2 decoder accepts a single flat union or a single intersection.
# Mixed Boolean groups or parentheses need an AST with separately checked operands.
MIXED = re.compile(r"\b(?:or|either)\b")
CONJUNCTION = re.compile(r"\b(?:and|both|plus|intersection)\b")
NUMBER = re.compile(r"\d+")
QUERY_LEAD = re.compile(r"^(?:(?:show|find|locate|lookup|retrieve|fetch|give|me|the|a|number|no|code|key|"
                        r"identifier|at|for|of|by|current|active|catalog|please)\b[\s:#-]*)*$")
DOC_WORDS = frozenset({"id", "document", "record", "object", "entry"})
GRAMMAR = DOCUMENT_CONTEXT | frozenset(
    "applicable matching eligible authorized relevant valid is was does do did can could would".split()
)


def forms(word):
    # WordNet's noun detachment rules. Accept a proposed base only if present in
    # the relevant typed dictionary; an exact sense takes precedence.
    rules = (("ies", "y"), ("men", "man"), ("ches", "ch"), ("shes", "sh"),
             ("sses", "ss"), ("xes", "x"), ("zes", "z"), ("ses", "s"), ("s", ""))
    for ending, replacement in rules:
        if len(word) > len(ending) + 1 and word.endswith(ending):
            yield word[:-len(ending)] + replacement


class Engine(Fourth):
    def __init__(self, scale, workdir, model_dir):
        super().__init__(scale, workdir, model_dir)
        self.tech = json.loads((HERE / "technical-nouns.json").read_text("utf8"))

    @lru_cache(maxsize=512)
    def descriptor(self, terms):
        if not terms:
            return super().descriptor(terms)
        # Enforce scope for qualified phrases before delegating suffix matching.
        suffix = []
        for term in reversed(terms):
            if term in BOUNDARIES:
                break
            suffix.insert(0, term)
        if len(suffix) > 1:
            if any(word in self.tech or self.conflicting_qualifier(word) for word in suffix[:-1]
                   if word not in GRAMMAR):
                return None, 0., "external technical namespace"
            if suffix[-1] in DOC_WORDS:
                stop = len(suffix) - 1
                while stop and suffix[stop - 1] in DOC_WORDS:
                    stop -= 1
                if stop and suffix[stop - 1] not in GRAMMAR:
                    return None, 0., "unbound document namespace"
        bound, score, evidence = super().descriptor(terms)
        if bound or len(terms) < 2:
            return bound, score, evidence
        modifier, head = terms[-2:]
        qualified = self.types["function"]
        heads = self.types["head"]
        m = next((form for form in (modifier, *forms(modifier)) if form in qualified), None)
        h = next((form for form in (head, *forms(head)) if form in heads), None)
        if m and h and (m, h) != (modifier, head):
            selected, confidence, detail = super().descriptor((*terms[:-2], m, h))
            if selected == "unit":
                return selected, confidence, "typed noun inflection: " + detail
        return None, score, evidence

    def parse(self, text):
        logical_text = re.sub(r"\bif\s+(?:active|current)\s*[.!?,]*$", "", text)
        if LOGICAL.search(logical_text) or (MIXED.search(text) and CONJUNCTION.search(text)):
            return [], "unsupported_logical_expression"
        if any(c in text for c in "()") and len(NUMBER.findall(text)) > 1:
            return [], "unsupported_grouped_expression"
        refs, reason = super().parse(text)
        if not refs:
            return refs, reason
        # If the E2 numeric-prefix fallback matched a *following* noun, an
        # unrecognized noun before the same number must not be discarded.
        previous = 0
        for hit in NUMBER.finditer(text):
            before = text[previous:hit.start()]
            terms = re.findall("[a-z]+", before)
            previous = hit.end()
            after = re.match(r"^[ \t-]+([a-z]+)\b", text[hit.end():])
            if not after or not (after[1] in self.places or after[1] in self.bound_names):
                continue
            while terms and terms[-1] in MARKERS | {"numbered", "labelled", "labeled", "identified", "as", "by"}:
                terms.pop()
            if not self.descriptor(tuple(terms[-4:]))[0] and not QUERY_LEAD.fullmatch(before.strip()):
                return [], "conflicting_quantity_context"
        return refs, reason
