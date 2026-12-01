"""Qualification-only adapter preserving source roots in each compact route."""
from itertools import groupby
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/context")]
from eaief.context import ContextService
from eaief.context._package import canonical
from rework_measure import run


class OriginContext(ContextService):
    def _open(self,ref):
        grant,packet=super()._open(ref)
        if packet["context"]["compression"]["strategy"] not in ("lexical","reference"):
            return grant,packet
        lines=[]
        # Consume each route's own order: lexical ranks candidates, reference resolves source-ordered refs.
        for (scope,known,start,end),group in groupby(packet["documents"],lambda d:(d["scope"],d["known"],d["valid_from"],d["valid_until"])):
            lines.append(canonical(dict(scope=scope,known=known,valid=[start,end])).decode())
            for doc in group:
                lines.append(canonical({k:doc[k] for k in ("kind","root","text","unit")}).decode())
        prompt=("<|im_start|>user\nRead these authorized records.\n"+"\n".join(lines)+"\n"+grant["question"]+" "+
                grant.get("prompt_suffix","")+"<|im_end|>\n<|im_start|>assistant\n")
        return grant,dict(packet,prompt=prompt)


if __name__=="__main__":
    run(*(Path(x).resolve() for x in sys.argv[1:6]),sys.argv[6],Path(sys.argv[7]).resolve(),
        port_type=OriginContext,guidance="")
