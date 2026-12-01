"""Check each existing lossless layout against its sealed origin on all original input keys."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import checked,read,ref,OUT
from verify_system_root_causes_025 import immutable

BASE=OUT.parent
MEMBER="src/eaief/context/choices.py"


def verify():
    render={};archives={}
    for version in ("030","031","032","033"):
        package=BASE/f"release-{version}/candidate/EAIEF-REF.zip";archives[version]=ref(package)
        with ZipFile(package) as archive:
            module={};exec(compile(archive.read(MEMBER),MEMBER,"exec"),module)
            render[version]=module["choice_prompt"]
    old=BASE/"remediation-031/gate/end.json";seal=read(old);plan=read(checked(seal["registration"]))
    public=read(checked(plan["public_metadata"]))
    fields=["kind","text","unit","scope","root","valid_from","valid_until","known"]
    keys=set();layouts={v:0 for v in ("030","031","032")}
    for mode,r in seal["regimes"].items():
        for file in r["rows"]:
            with closing(sqlite3.connect(checked(file).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                for task,arm,seed,snapshot,options in db.execute("""
                    SELECT task,variant,seed,json_extract(raw,'$.evidence'),json_extract(raw,'$.options') FROM cells"""):
                    key=(mode,task,arm,seed);assert key not in keys
                    keys.add(key)
                    records=[json.dumps({f:d[f] for f in fields},ensure_ascii=False,sort_keys=True,separators=(",",":")) for d in json.loads(snapshot)]
                    args=(public[task]["prompt"]+" Choose the outcome consistent with this request and the scoped records.",records,json.loads(options))
                    for previous,kwargs in (("031",{}),("030",{"expand":False}),("032",{"sectioned":True})):
                        for compact in (False,True):
                            assert render["033"](*args,compact=compact,**kwargs)==render[previous](*args,compact=compact)
                            layouts[previous]+=1
    assert len(keys)==288 and set(layouts.values())=={576}
    return immutable(BASE/"remediation-033/review/renderer-contract.json",dict(verifier=ref(Path(__file__)),archives=archives,original_inputs=ref(old),
        original_keys=len(keys),byte_equal_full_and_compact=layouts,total_byte_comparisons=sum(layouts.values()),
        scope="Compare serialized inputs only. Native admissibility and actual inference are evaluated by separate package-bound runs."))


if __name__=="__main__":print(verify())
