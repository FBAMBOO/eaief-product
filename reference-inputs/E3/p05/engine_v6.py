"""Explicit document-ID references retain the published ID namespace across normal request syntax."""
from functools import lru_cache

from engine_v5 import DOC_WORDS, GRAMMAR, Engine as Fifth

DOCUMENT_NOUNS = DOC_WORDS | frozenset("row item entity catalog catalogue evidence source result".split())
# Closed vocabulary describes the request grammar. Arbitrary business nouns
# cannot establish the document namespace even if followed by the literal ID.
RELATIVES = frozenset(
    "who which whose that has have having with bearing bears containing contains carrying carries "
    "matching matches matched designated identified specified specifying referenced referencing "
    "called named noted listed stating indicates marked numbered showing equal equals assigned"
    .split()
)
REQUEST = GRAMMAR | frozenset(
    "please kindly read return list choose select lookup display obtain access inspect resolve open "
    "search pick take share point pull give bring see need want show look provide catalogue canonical "
    "single selected associated requested indicated exact explicit registered verified available given "
    "corresponding identified should information details data detail the its by where that for from "
    "what who which how you can we i tell want is keyed key primary literal evaluate using belongs".split()
)
ID_CONTEXT = DOCUMENT_NOUNS | RELATIVES | REQUEST


class Engine(Fifth):
    @lru_cache(maxsize=512)
    def descriptor(self, terms):
        if terms and terms[-1] == "id":
            # Grammar words alone may introduce the field. Any intervening
            # semantic noun must be a catalog-object noun before selecting id.
            # With an unknown noun, use the preceding conservative resolver.
            context = terms[:-1]
            if all(word in ID_CONTEXT for word in context):
                return "id", 1., "explicit catalog id"
            if context[-1] in RELATIVES | DOCUMENT_NOUNS:
                return None, 0., "unbound owner of catalog id"
        return super().descriptor(terms)
