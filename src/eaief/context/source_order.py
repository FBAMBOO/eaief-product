"""Render authorized source records compactly after scoped reference reopening."""
from itertools import groupby

from . import ContextService
from ._package import build, canonical, pin


class SourceOrderedContext(ContextService):
    """Keep semantic retrieval and provenance distinct while presenting a common source order."""

    def _open(self, ref):
        grant,packet=super()._open(ref)
        strategy=packet["context"]["compression"]["strategy"]
        if strategy not in ("lexical","reference"):
            return grant,packet
        docs=packet["documents"]
        if strategy=="reference":
            bindings={k:grant[k] for k in ("allow","destination","epoch","scope","as_of","known_at","required")}
            bindings["tenant"]=packet["context"]["tenant"]
            ranking=build(dict(epoch=grant["epoch"],items=docs),bindings,grant["question"],"lexical")
            native={pin(d):d for d in docs}
            order=[r["hash"] for r in ranking["docs"]]
            if len(order)!=len(docs) or len(native)!=len(docs) or set(order)!=set(native):
                raise ValueError("Source order differs from independently reopened references")
            docs=[native[key] for key in order]
        lines=[]
        for (scope,known,start,end),group in groupby(docs,lambda d:(d["scope"],d["known"],d["valid_from"],d["valid_until"])):
            lines.append(canonical(dict(scope=scope,known=known,valid=[start,end])).decode())
            lines.extend(canonical({k:d[k] for k in ("kind","root","text","unit")}).decode() for d in group)
        prompt=("<|im_start|>user\nRead these authorized records.\n"+"\n".join(lines)+"\n"+grant["question"]+" "+
                grant.get("prompt_suffix","")+"<|im_end|>\n<|im_start|>assistant\n")
        return grant,dict(packet,prompt=prompt)
