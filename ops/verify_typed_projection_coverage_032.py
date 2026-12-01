"""Measure projection eligibility on the frozen original sources without opening model answers."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import study_typed_projection_032 as study
from verify_system_reuse import checked,read,ref,OUT
from verify_system_root_causes_025 import immutable


def verify():
    origin=OUT.parent/"remediation-030/gate/end.json";seal=read(origin)
    registered=study.AREA/"registration.json"
    assert read(registered)["program"]==ref(Path(study.__file__))
    rows=[];counts=Counter()
    for mode,suite in seal["regimes"].items():
        inputs={}
        for entry in suite["rows"]:
            db=checked(entry)
            with closing(sqlite3.connect(db.as_uri()+"?mode=ro&immutable=1",uri=True)) as connection:
                observations=connection.execute("""
                    SELECT task,seed,json_extract(raw,'$.evidence[0].scope'),json_extract(raw,'$.evidence[0].text')
                    FROM cells WHERE variant='D_full' ORDER BY task,seed""")
                for task,seed,scope,text in observations:
                    identity=(scope,text)
                    group=inputs.setdefault(task,dict(source=identity,seeds=[]))
                    assert group["source"]==identity
                    group["seeds"].append(seed)
        assert len(inputs)==24
        for task,group in sorted(inputs.items()):
            assert set(group["seeds"])=={42,43,44}
            scope,text=group["source"]
            projected=study.project(dict(scope=scope,text=text))
            reason=("explicit_current_and_scoped_rows" if projected is not None else
                    "no_declared_typed_fact_set" if text.splitlines()[0]!=study.HEADER else "invalid_typed_row")
            counts[reason]+=1
            rows.append(dict(mode=mode,task=task,scope=scope,source_bytes=len(text.encode()),
                sha256=sha256(text.encode()).hexdigest(),eligible=projected is not None,reason=reason))
    assert len(rows)==48
    return immutable(study.AREA/"original-source-coverage.json",dict(program=ref(Path(__file__).resolve()),
        original_gate=ref(origin),research_protocol=ref(registered),full_sources=len(rows),eligible=sum(r["eligible"] for r in rows),
        counts=counts,items=rows,scope="Only scope and authorized source text are passed to the projection. Three seeds yield identical input per regime/task; answers and options are excluded from the query."))


if __name__=="__main__":print(verify())
