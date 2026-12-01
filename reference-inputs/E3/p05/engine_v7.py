"""Bind canonical IDs within the local noun phrase or a typed catalog relation."""
from functools import lru_cache
from engine_v6 import DOCUMENT_NOUNS, ID_CONTEXT, RELATIVES, Engine as Sixth

DETERMINERS = frozenset("a an the this that these those my our its".split())
FOCUS = frozenset("exactly specifically namely particularly directly only".split())
# Published synthetic information lab source values / query schema (E1 search_lab.py).
CATALOG_SUBJECTS = DOCUMENT_NOUNS | frozenset("rebate refund allowance".split())
RELATION_PREPOSITIONS = frozenset("with to by via under".split())


class Engine(Sixth):
    @lru_cache(maxsize=512)
    def descriptor(self, terms):
        if not terms or terms[-1] != "id":
            return super().descriptor(terms)
        context = terms[:-1]
        noun_phrase = context
        for i, word in enumerate(context):
            if word in DETERMINERS | FOCUS:
                noun_phrase = context[i+1:]
        if noun_phrase and noun_phrase[-1] in DOCUMENT_NOUNS:
            if all(w in ID_CONTEXT for w in noun_phrase):
                return "id", 1., "catalog noun phrase + id"
        if len(context) >= 3 and context[-1] in RELATION_PREPOSITIONS:
            participle = context[-2].endswith(("ed", "ing")) or context[-2] in RELATIVES
            if participle and context[-3] in CATALOG_SUBJECTS:
                return "id", 1., "typed catalog relation + id"
        return super().descriptor(terms)
