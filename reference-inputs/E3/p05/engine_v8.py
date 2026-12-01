"""Lex and bind canonical catalog IDs before semantic decoding of other references."""
from functools import lru_cache
import json
import re
from pathlib import Path
from engine_v7 import CATALOG_SUBJECTS, DETERMINERS, FOCUS, Engine as Seventh
from engine_v6 import DOCUMENT_NOUNS, RELATIVES, REQUEST

ID_LITERAL = re.compile(r"\bid\s*[:#]?\s*(?=[0-9])")
PREPOSITION = frozenset(
    "at by for from of on in to under via over into concerning about against behind regarding using as per".split()
)
POSSESSIVE = frozenset("with has have having whose carrying bears bearing contains containing".split())
PARTICLES = frozenset("up out down through back forward off away along over".split())
SYNTAX = PREPOSITION | DETERMINERS | FOCUS | frozenset("and or both either please me us now currently".split())


class Engine(Seventh):
    def __init__(self, scale, workdir, model_dir):
        super().__init__(scale, workdir, model_dir)
        lex = json.loads(Path(__file__).with_name("grammar.json").read_text("utf8"))
        self.verbs = set(lex["verb_only"]) | REQUEST | RELATIVES
        self.adverbs = set(lex["adverb"])
        self.adjectives = set(lex["adjective"])

    @lru_cache(maxsize=1024)
    def document_owner(self, terms):
        # Inspect only the noun phrase attached to the ID. A request verb,
        # determiner or prepositional phrase introduces a new syntactic scope.
        if not terms:
            return True
        head = terms[-1]
        if head in POSSESSIVE:
            if head == "with" and len(terms) > 1 and terms[-2].endswith(("ed", "ing")):
                return self.document_owner(terms[:-2])
            return self.document_owner(terms[:-1])
        if head in SYNTAX or head in self.adverbs or head in PARTICLES:
            return True
        if head not in CATALOG_SUBJECTS:
            if head not in self.verbs:
                return False
            # A command verb can also be a noun (e.g. a financial return).
            # A preceding lexical noun makes that compound an external owner.
            return (len(terms) == 1 or terms[-2] in SYNTAX | PARTICLES | CATALOG_SUBJECTS
                    or terms[-2] in self.verbs or terms[-2] in self.adverbs)
        for term in reversed(terms[:-1]):
            if term in CATALOG_SUBJECTS:
                continue
            if term in SYNTAX or term in self.verbs or term in self.adverbs or term in PARTICLES:
                return True
            if term in self.tech or self.conflicting_qualifier(term):
                return False
            if term in self.adjectives:
                continue
            return False
        return True

    def parse(self, text):
        last = 0
        parts = []
        for match in ID_LITERAL.finditer(text):
            before = text[last:match.start()]
            # Preserve punctuation boundaries and do not attach a noun from a
            # previous number, sentence, quoted example, or completed clause.
            clause = re.split(r"[.;,()?!\n0-9]", before)[-1]
            words = tuple(re.findall("[a-z]+",clause.replace("'s", "").replace("’s", "")))
            if not self.document_owner(words):
                return [], "unbound_id_owner"
            parts.extend((before, " canonical catalog id:"))
            last = match.end()
        if parts:
            parts.append(text[last:])
            text = "".join(parts)
        return super().parse(text)

    @lru_cache(maxsize=512)
    def descriptor(self, terms):
        if terms[-3:] == ("canonical", "catalog", "id"):
            return "id", 1., "canonical ID operator"
        return super().descriptor(terms)
