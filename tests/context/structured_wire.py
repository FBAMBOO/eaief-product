"""Isolated W06-T03 trial of canonical, source-ordered rows and shared metadata."""
from itertools import groupby
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/context")]
from eaief.context import ContextService
from eaief.context._package import canonical
from rework_measure import run


def compact_rows(rows,entities,include_root):
    # Ranking still decides what enters the projection; presentation follows original record order.
    order={entity:i for i,entity in enumerate(entities)}
    ordered=sorted(rows,key=lambda r:order[r["source_ref"]["id"]])
    shared=("scope","known","valid_from","valid_until")
    keys=("kind","text","unit","root") if include_root else ("kind","text","unit")
    fragments=[]
    for values,group in groupby(ordered,key=lambda row:tuple(row[k] for k in shared)):
        # Each block gives the exact effective interval and observation time for every following row.
        fragments.append(canonical(dict(zip(shared,values))).decode())
        fragments.extend(canonical({k:row[k] for k in keys}).decode() for row in group)
    return "\n".join(fragments)


class StructuredContext(ContextService):
    def _open(self,ref):
        grant,packet=super()._open(ref)
        strategy=packet["context"]["compression"]["strategy"]
        if strategy not in ("reference","lexical"):
            return grant,packet
        data=compact_rows(packet["documents"],grant["entities"],strategy=="reference")
        prompt=("<|im_start|>user\nRead these authorized records.\n"+data+"\n"+grant["question"]+" "+
                grant.get("prompt_suffix","")+"<|im_end|>\n<|im_start|>assistant\n")
        return grant,dict(packet,prompt=prompt)


if __name__=="__main__":
    run(*(Path(x).resolve() for x in sys.argv[1:6]),sys.argv[6],Path(sys.argv[7]).resolve(),
        port_type=StructuredContext,guidance="")
