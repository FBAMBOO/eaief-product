"""Apply the existing authorized lexical presentation order only after every source reference has reopened."""
from itertools import groupby
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/context")]
from eaief.context._package import build,canonical,pin
from origin_wire import OriginContext
from rework_measure import run


class OrderedReference(OriginContext):
    def _open(self,ref):
        grant,packet=super()._open(ref)
        if packet["context"]["compression"]["strategy"]!="reference":
            return grant,packet
        # Superclass has already rechecked M02/M03/M05 and hydrated each exact evidence root.
        docs=packet["documents"]
        bindings={k:grant[k] for k in ("allow","destination","epoch","scope","as_of","known_at","required")}
        bindings["tenant"]=packet["context"]["tenant"]
        ranking=build(dict(epoch=grant["epoch"],items=docs),bindings,grant["question"],"lexical")
        index={pin(d):d for d in docs}
        order=[r["hash"] for r in ranking["docs"]]
        if len(order)!=len(docs) or len(index)!=len(docs) or set(order)!=set(index):
            raise ValueError("Presentation order cannot add, replace or drop hydrated evidence")
        lines=[]
        ordered=(index[h] for h in order)
        for (scope,known,start,end),group in groupby(ordered,lambda d:(d["scope"],d["known"],d["valid_from"],d["valid_until"])):
            lines.append(canonical(dict(scope=scope,known=known,valid=[start,end])).decode())
            lines.extend(canonical({k:d[k] for k in ("kind","root","text","unit")}).decode() for d in group)
        prompt=("<|im_start|>user\nRead these authorized records.\n"+"\n".join(lines)+"\n"+grant["question"]+" "+
                grant.get("prompt_suffix","")+"<|im_end|>\n<|im_start|>assistant\n")
        return grant,dict(packet,prompt=prompt)


if __name__=="__main__":
    run(*(Path(x).resolve() for x in sys.argv[1:6]),sys.argv[6],Path(sys.argv[7]).resolve(),
        port_type=OrderedReference,guidance="")
