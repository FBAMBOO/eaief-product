"""Check every native input before opening the key; rebuild expected actions from the physical source ledger."""
from collections import Counter,defaultdict
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from seal_serialized_development_040 import AREA,BASE,PANEL,KEY,AAD,ARMS
from system_retrieval_envelope_diagnosis_033 import NOTE,USER
from verify_system_native_render_bytes import decode,vocabulary
from verify_system_policy_seal import wire
from verify_system_retrieval_blind_031 import reopen_gold
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()
GROUPS=("same","different","insufficient","withdrawn","root","scope")


def unpack(text,doc,q,options,arm):
    header,user=text.split(USER)
    inputs,tail=user.rsplit("\nOptions:\n",1)
    assert header.endswith(NOTE)==(arm=="original_035")
    suffix="<|im_end|>\n<|im_start|>assistant\n"
    assert tail.endswith(suffix)
    offered=tail[:-len(suffix)].splitlines()
    assert [json.loads(v[3:]) for v in offered]==options and [v[:3] for v in offered]==["A. ","B. ","C. "]
    if arm=="original_035":
        question,source=inputs.split("\nAuthorized records:\n")
    else:
        source,question=inputs.rsplit("\nQuestion:\n",1)
        assert source.startswith("Authorized records:\n")
        source=source.removeprefix("Authorized records:\n");question="Question:\n"+question
    assert question.startswith("Question:\n") and json.loads(question[len("Question:\n"):])==q
    if arm in ("original_035","rows_first_plain"):
        assert source.startswith("Source text:\n")
        content,attributes=source[len("Source text:\n"):].rsplit("\nSource attributes: ",1)
        lines=content.split("\n")
        assert all(row.startswith("| ") for row in lines)
        restored=dict(json.loads(attributes),text="\n".join(row[2:] for row in lines))
    else:
        assert "\n" not in source
        restored=json.loads(source)
    assert restored==doc
    return header.removesuffix(NOTE)


def target(db,q,g):
    world=g["world"]
    [(domain,root,scope,left,right)]=db.execute("SELECT domain,root,scope,first_id,second_id FROM reference_register WHERE world=?",(world,))
    assert (domain,root,scope)==(g["domain"],q["doc"]["root"],q["doc"]["scope"]) and left!=right
    records=db.execute("SELECT seq,kind,subject,lot FROM events WHERE world=? ORDER BY seq",(world,)).fetchall()
    assert [n for n,_,_,_ in records]==list(range(1,len(records)+1))
    expected=[dict(event=k,part=s,lot=v) for _,k,s,v in records]
    for body in (q["doc"]["text"][:640],q["doc"]["text"]):
        assert [json.loads(line.removeprefix("Register entry ")) for line in body.splitlines() if line.startswith("Register entry ")]==expected
    live={};withdrawals=0
    for _,kind,subject,lot in records:
        if kind=="confirmed":live[subject]=lot
        elif kind=="withdrawn":
            assert live.pop(subject)==lot
            assert db.execute("SELECT before_count,after_count FROM withdrawals WHERE world=? AND subject=? AND prior_lot=?",
                              (world,subject,lot)).fetchall()==[(1,0)]
            withdrawals+=1
        else:assert kind=="draft"
    assert live==dict(db.execute("SELECT subject,lot FROM current_lot WHERE world=?",(world,))) and left in live
    condition=("withdrawn" if withdrawals else "insufficient") if right not in live else ("same" if live[left]==live[right] else "different")
    assert condition==g["state"]
    if g["group"]=="decision":
        assert re.findall(r"part-[a-f0-9]{8}",q["question"])==[left,right]
        actions=re.findall(r"select '([^']+)'",q["question"])
        assert actions==g["actions"] and set(actions)==set(q["orders"][0])
        return actions[2] if right not in live else actions[int(live[left]!=live[right])]
    assert g["group"] in ("root","scope") and "exact "+g["group"]+" identifier" in q["question"]
    return {"root":root,"scope":scope}[g["group"]]


def paired(bits,left,right):
    c=Counter()
    for values in bits:
        x,y=values[left],values[right]
        c["both" if x and y else "gain" if x else "harm" if y else "neither"]+=1
    return dict(n=sum(c.values()),both=c["both"],gain=c["gain"],harm=c["harm"],neither=c["neither"],net=c["gain"]-c["harm"])


def verify():
    seal=ref(AREA/"end.json");e=read(checked(seal));p=read(checked(e["protocol"]))
    assert p["scorer"]==ref(SELF) and e["candidate"]==p["candidate"] and p["subject"]==e["subject"]
    causal=read(checked(e["admission"]));start=read(checked(e["start"]))
    assert start["causal_end"]==causal["sealed"] and causal["eligible_for_new_development"] and causal["eligible_form"]=="data_original_json"
    assert p["registered_at"]<=read(checked(causal["sealed"]))["finished"]<=start["started"]<=e["sealed_at"]
    assert p["commitment"]==ref(PANEL/"commitment.json")
    commit=read(checked(p["commitment"]));questions={q["id"]:q for q in read(checked(p["public"]))}
    assert p["causal_protocol"]==causal["registration"]==commit["prerequisite"] and commit["registered_at"]<=p["registered_at"]
    assert commit["modes"]==["fixed","free"] and commit["seeds"]==[42,43,44] and commit["arms"]==list(ARMS)
    assert p["logical_cells"]==commit["logical_cells"]==576 and all(q["orders"]==[q["orders"][0][i:]+q["orders"][0][:i] for i in range(3)] for q in questions.values())
    materials=read(checked(p["packets"]));index={(x["id"],x["mode"],x["seed"],x["arm"]):x["prompt"] for x in materials["keys"]}
    assert len(index)==576 and set(index)=={(i,m,s,a) for i in questions for m in commit["modes"] for s in commit["seeds"] for a in ARMS}
    obj=read(checked(p["subject"]));model=Path(read(checked(obj["source"]))["cached"]);vocab=vocabulary(model)
    assert obj["candidate"]==p["candidate"] and obj["assets"]["weights"]==p["weight"]
    spans=[]
    for link in e["resources"]:
        w=read(checked(link));assert w["model"]==p["weight"] and w["cpu_threads"]==8 and w["before"]["ProcessId"]==w["after"]["ProcessId"]
        spans.append((w["started"],w["finished"]))
    assert spans
    source_answers={};uses=Counter();physical={};choices={};headers=set();tokens=Counter()
    with closing(sqlite3.connect(checked(e["raw"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone()==("ok",)
        for req,t0,t1,data,h in db.execute("SELECT request_id,started,ended,raw,sha256 FROM calls"):
            b=json.loads(data);body=b["body"];ids=body["prompt"];response=b["response"]
            assert h==sha256(data).hexdigest() and req==b["request"]==sha256(wire(body)).hexdigest()
            assert any(begin<=t0<=t1<=end for begin,end in spans) and b["weight"]==p["weight"] and decode(ids,vocab)==b["prompt"].encode()
            assert body==dict(prompt=ids,seed=body["seed"],temperature=0,grammar="root ::= [ABC]",stop=["\n"],cache_prompt=False,n_predict=2)
            selected=None
            if response is not None:
                assert len(ids)+2<=1024 and response["tokens_evaluated"]==len(ids) and Path(response["model"]).samefile(model)
                assert response["prompt"]==b["prompt"] and 0<response["tokens_predicted"]<=2
                letter=response["content"].strip();assert letter in "ABC" and len(letter)==1
                if not response["truncated"]:selected=letter
                tokens.update(physical_sent=1,actual_input=len(ids),actual_output=response["tokens_predicted"],truncated=int(response["truncated"]))
            else:
                assert len(ids)+2>1024
                tokens["refused"]+=1
            assert b["refused"]==(response is None)
            physical[req]=(b["prompt"],sha256(wire(ids)).hexdigest(),body["seed"],selected)
        for i,m,s,a,req in db.execute("SELECT case_id,mode,seed,arm,request_id FROM cells"):
            key=i,m,s,a;assert key not in choices and req in physical
            prompt,ids_hash,seed,selected=physical[req];tag=index[key];mat=materials["prompts"][tag]
            assert seed==s and mat["token_id_sha256"]==ids_hash and prompt==mat["text"] and sha256(prompt.encode()).hexdigest()==tag
            q=questions[i];opts=q["orders"][s-42];doc=q["doc"]
            if a=="baseline":doc=dict(doc,text="No retrieved records.",scope="session",root="snapshot/session")
            else:doc=dict(doc,text=doc["text"][:640] if m=="fixed" else doc["text"])
            headers.add(unpack(prompt,doc,q["question"],opts,a))
            choices[key]=(opts["ABC".index(selected)] if selected is not None else None,req)
            uses[req]+=1
    assert len(headers)==1 and set(uses)==set(physical) and set(choices)==set(index)
    for i in questions:
        for s in commit["seeds"]:assert choices[i,"fixed",s,"baseline"]==choices[i,"free",s,"baseline"]
    # Sealing all four arms, both budgets and all rotations precedes decryption.
    gold,release=reopen_gold(PANEL,KEY,AAD,{"commitment":p["commitment"]},seal)
    assert set(gold)==set(questions)
    facts=read(checked(p["commitment"]))
    with closing(sqlite3.connect(checked(facts["source_registry"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone()==("ok",)
        assert db.execute("select count(*),sum(before_count),sum(after_count) from withdrawals").fetchone()==(4,4,0)
        for i,q in questions.items():
            answer=target(db,q,gold[i]);assert answer==gold[i]["target"];source_answers[i]=answer
    regimes={};eligible=[]
    for m in commit["modes"]:
        totals=Counter();groups=defaultdict(Counter);rows=[];counterfactual={};strata=defaultdict(list);ids=[]
        for i,q in questions.items():
            g=gold[i];group=g["state"] if g["group"]=="decision" else g["group"]
            for s in commit["seeds"]:
                goal=source_answers[i];opts=q["orders"][s-42];values={a:int(choices[i,m,s,a][0]==goal) for a in ARMS}
                rows.append(values);strata[group].append(values);totals.update(values);groups[group].update(values)
                counterfactual[g["family"],group,s]=values
                ids.append(dict(id=i,group=group,seed=s,gold_letter="ABC"[opts.index(goal)],target=goal,answers={a:choices[i,m,s,a] for a in ARMS}))
        assert set(groups)==set(GROUPS) and all(len(strata[k])==12 for k in GROUPS)
        pairs={k:{a:sum(counterfactual[f,"same",s][a]*counterfactual[f,k,s][a] for f in {g["family"] for g in gold.values()} for s in commit["seeds"]) for a in ARMS} for k in ("different","insufficient","withdrawn")}
        contrasts={f"{a}/{b}":paired(rows,a,b) for a,b in (("original_035","baseline"),("rows_first_plain","baseline"),
            ("source_json","baseline"),("source_json","original_035"),("source_json","rows_first_plain"),("rows_first_plain","original_035"))}
        criteria=dict(extra_net_over_plain=contrasts["source_json/rows_first_plain"]["net"]>0,
            total_holds_original=totals["source_json"]>=totals["original_035"],
            groups_hold_plain=all(v["source_json"]>=v["rows_first_plain"] for v in groups.values()),
            business_and_identity_hold_original=all(sum(groups[k]["source_json"] for k in sub)>=sum(groups[k]["original_035"] for k in sub) for sub in (GROUPS[:4],GROUPS[4:])),
            counterfactuals_hold_plain=all(v["source_json"]>=v["rows_first_plain"] for v in pairs.values()))
        eligible.append(all(criteria.values()))
        regimes[m]=dict(per_arm=72,totals=totals,groups=groups,contrasts=contrasts,by_group_json_vs_plain={k:paired(strata[k],"source_json","rows_first_plain") for k in GROUPS},
                        correct_for_both_counterfactuals=pairs,criteria=criteria,keys=ids)
    return immutable(AREA/"review.json",dict(program=ref(SELF),protocol=e["protocol"],raw_seal=seal,subject=p["subject"],release=release,
        regimes=regimes,physical_requests=len(physical),shared_identical_requests=576-len(physical),physical_tokens=tokens,logical_cells=576,
        source_withdrawals=4,eligible_for_candidate_consideration=all(eligible),package_created=False))


if __name__=="__main__":print(verify())
