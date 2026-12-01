"""Check all four counterfactual records against the same receiver anchors before inference."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_identity_factor_040 import BASE, ORDER
from verify_identity_transfer_040 import derive
from verify_system_reuse import checked, read, ref
from verify_system_root_causes_025 import immutable


def check():
    plan=read(BASE/"protocol.json");reg=read(checked(plan["registration"]));original={q["id"]:q for q in read(checked(reg["public"]))}
    panels={s:{q["id"]:q for q in read(checked(plan["public"][s]))} for s in ORDER[:-1]}
    keys=set.intersection(*(set(m) for m in panels.values()));assert len(keys)==6 and all(len(m)==6 for m in panels.values())
    panels["both"]={k:original[k] for k in keys};counts=Counter();cases=[]
    for k in sorted(keys):
        origin=original[k];u,v=re.search(r"compare (id-[0-9a-f]+) with (id-[0-9a-f]+)\.",origin["question"]).groups()
        unknown=re.findall(r"'([^']+)'",origin['question'])[-1]
        signatures={}
        for state,items in panels.items():
            q=items[k];assert q['question']==origin['question'] and q['orders']==origin['orders'] and q['id']==origin['id']
            sig={}
            for n,(old,line) in enumerate(zip(origin['record'].splitlines(),q['record'].splitlines(),strict=True)):
                assert len(old)==len(line)
                if line.startswith(('Working suggestion {','Final pair finding {')):
                    role,body=line.split(' {',1); data=json.loads('{'+body);old_data=json.loads('{'+old.split(' {',1)[1]);assert data['pair']==old_data['pair']
                    local=role=='Working suggestion';assert local==(set(data['pair'])=={u,v})
                    enabled=(local and state in ('prototype_only','both')) or (not local and state in ('foreign_final_only','both'))
                    assert data['finding']==(old_data['finding'] if enabled else 'unspecified')
                    assert line in q['record'][:640];sig[role]=[n,data['pair'],enabled]
                else:assert old==line
            for mode,doc in (('fixed',q['record'][:640]),('free',q['record'])):
                assert derive(q['question'],doc,q['orders'][0])==unknown
                counts[state+'/'+mode]+=3
            signatures[state]=sig
        cases.append(dict(id=k,source_shape=signatures))
    oldend=read(checked(plan['prior']));observed=set()
    for f in read(checked(oldend['versions']['036']))['raw']:
        with closing(sqlite3.connect(checked(f).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            for raw,h in db.execute("select raw,sha256 from cells where arm='D_full'"):
                r=json.loads(raw)
                if r['id'] in keys:
                    assert sha256(raw).hexdigest()==h and r['documents'][0]['text']==(original[r['id']]['record'][:640] if r['mode']=='fixed' else original[r['id']]['record'])
                    assert r['options']==original[r['id']]['orders'][r['seed']-42]
                    observed.add((r['id'],r['mode'],r['seed']))
    assert len(observed)==36 and set(counts.values())=={18} and len(counts)==8
    return immutable(BASE/'input-review.json',dict(program=ref(Path(__file__).resolve()),protocol=ref(BASE/'protocol.json'),
        trial_sizes=counts,original_anchors_checked=len(observed),same_business_answer_all_144=True,checked_cases=cases))


if __name__=='__main__':print(check())
