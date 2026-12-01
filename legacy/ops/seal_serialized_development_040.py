"""Register new, counterfactual paired source records and commit a separate encrypted answer key."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
from secrets import SystemRandom,token_bytes,token_hex
import sqlite3
import sys
import win32crypt
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_policy_seal import now,wire,write
from verify_system_reuse import OUT,checked,read,ref

BASE=OUT.parent/"remediation-040/serialized-source"
AREA=BASE/"development"
PANEL=AREA/"panel"
KEY=Path(os.environ["LOCALAPPDATA"])/"EAIEF/independent-oracles/serialized-development-040.dpapi"
AAD=b"EAIEF 040 full-source serialized independent development"
SELF=Path(__file__).resolve()
DOMAINS=(
    ("bicycle wheel assembly","rim","rolling lot","Pair these rims.","Sort the rims apart.","Ask for the lot record."),
    ("ceramic tile mosaics","tile","glaze batch","Place tiles together.","Split the tiles.","Check the glaze register."),
    ("sail repair loft","panel","cloth roll","Cut one repair patch.","Cut separate patches.","Request roll evidence."),
    ("Braille plate production","plate","embossing master","Bind as one edition.","Bind separately.","Obtain master provenance."))
STATES=("same","different","insufficient","withdrawn")
ARMS=("baseline","original_035","rows_first_plain","source_json")


def tag(prefix):
    return prefix+"-"+token_hex(4)


def register():
    commit=PANEL/"commitment.json"
    if commit.exists():
        r=read(commit)
        assert r["generator"]==ref(SELF)
        for key in ("public","source_registry","sealed_gold"):checked(r[key])
        return ref(commit)
    assert not (BASE/"review.json").exists(), "The fresh panel must precede the causal result"
    PANEL.mkdir(exist_ok=True,parents=True)
    rng=SystemRandom();public=[];gold=[];source=PANEL/"source.sqlite"
    with closing(sqlite3.connect(source)) as db:
        db.executescript("""
          CREATE TABLE reference_register(world TEXT PRIMARY KEY,domain TEXT,root TEXT,scope TEXT,first_id TEXT,second_id TEXT);
          CREATE TABLE events(world TEXT,seq INTEGER,kind TEXT,subject TEXT,lot TEXT,PRIMARY KEY(world,seq));
          CREATE TABLE current_lot(world TEXT,subject TEXT,lot TEXT,PRIMARY KEY(world,subject));
          CREATE TABLE withdrawals(world TEXT PRIMARY KEY,subject TEXT,prior_lot TEXT,before_count INTEGER,after_count INTEGER);
        """)
        for domain,item,field,together,separate,request in DOMAINS:
            family=tag("family");left,right,other=[tag("part") for _ in range(3)]
            first,second=[tag("lot") for _ in range(2)]
            root,scope,third=[tag("node") for _ in range(3)]
            actions=[together,separate,request]
            decision_order=rng.sample(actions,3);identity_order=rng.sample([root,scope,third],3)
            counterfactual_question=(f"For {domain}, compare {item} {left} with {item} {right}. "
                f"If their current confirmed {field} is the same, select '{together}'; if different, select '{separate}'. "
                f"If either lacks a current confirmed {field}, select '{request}'. Choose the registered action.")
            for state in STATES:
                world=tag("world")
                db.execute("INSERT INTO reference_register VALUES(?,?,?,?,?,?)",(world,domain,root,scope,left,right))
                events=[("confirmed",left,first),("confirmed",other,second),("draft",right,first)]
                if state!="insufficient":events.append(("confirmed",right,second if state=="different" else first))
                for seq,(kind,subject,lot) in enumerate(events,1):
                    db.execute("INSERT INTO events VALUES(?,?,?,?,?)",(world,seq,kind,subject,lot))
                    if kind=="confirmed":db.execute("INSERT INTO current_lot VALUES(?,?,?)",(world,subject,lot))
                db.commit()
                if state=="withdrawn":
                    with db:
                        [(before,)]=db.execute("SELECT lot FROM current_lot WHERE world=? AND subject=?",(world,right))
                        removed=db.execute("DELETE FROM current_lot WHERE world=? AND subject=?",(world,right)).rowcount
                        db.execute("INSERT INTO events VALUES(?,?,?,?,?)",(world,len(events)+1,"withdrawn",right,before))
                    remaining=db.execute("SELECT count(*) FROM current_lot WHERE world=? AND subject=?",(world,right)).fetchone()[0]
                    assert removed==1 and remaining==0
                    with db:db.execute("INSERT INTO withdrawals VALUES(?,?,?,?,?)",(world,right,before,removed,remaining))
                actual=db.execute("SELECT kind,subject,lot FROM events WHERE world=? ORDER BY seq",(world,)).fetchall()
                lines=["Register entry "+wire(dict(event=kind,part=subject,lot=lot)).decode() for kind,subject,lot in actual]
                body="\n".join(lines)+"\nHistorical filing information. "+("Shelf labels record storage locations only. " * 15)
                assert len("\n".join(lines))<640<len(body)
                doc=dict(kind="value",root=root,scope=scope,known=1,valid_from=1,valid_until=40,unit="lot register",text=body)
                current=dict(db.execute("SELECT subject,lot FROM current_lot WHERE world=?",(world,)))
                target=(request if right not in current else together if current[left]==current[right] else separate)
                cases=[("decision",counterfactual_question,decision_order,target)]
                if state=="same":
                    cases.extend([("root","Which exact root identifier is carried by the provided source record?",identity_order,root),
                                  ("scope","Which exact scope identifier is carried by the provided source record?",identity_order,scope)])
                for group,question,order,answer in cases:
                    i=tag("sample");orders=[order[j:]+order[:j] for j in range(3)]
                    public.append(dict(id=i,question=question,orders=orders,doc=doc))
                    gold.append(dict(id=i,family=family,domain=domain,state=state,group=group,world=world,
                                     actions=actions,target=answer))
            db.commit()
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
    rng.shuffle(public);rng.shuffle(gold)
    assert len(public)==len(gold)==24
    write(PANEL/"public.json",wire(public))
    secret,nonce=token_bytes(32),token_bytes(12)
    raw=wire(dict(salt=token_hex(32),items=gold))
    write(PANEL/"oracle.bin",nonce+AESGCM(secret).encrypt(nonce,raw,AAD))
    KEY.parent.mkdir(parents=True,exist_ok=True)
    write(KEY,win32crypt.CryptProtectData(secret,"EAIEF serialized-source development",None,None,None,0))
    commitment=dict(registered_at=now(),generator=ref(SELF),prerequisite=ref(BASE/"registration.json"),
        public=ref(PANEL/"public.json"),source_registry=ref(source),sealed_gold=ref(PANEL/"oracle.bin"),
        plaintext_sha256=sha256(raw).hexdigest(),arms=ARMS,seeds=[42,43,44],modes=["fixed","free"],
        budgets=dict(fixed_source_chars=640,free_source_chars="complete",input_plus_output_tokens=1024,output_tokens=2,external_usd=0),
        question_count=24,logical_cells=576,groups=["same","different","insufficient","withdrawn","root","scope"],
        baseline="One identical no-retrieval reference per question/options/seed across treatments and budgets. Its empty source identity is deployment-local and does not carry the target register identity.",
        rule=dict(primary="For each budget, JSON must have a strictly positive net paired gain versus known records-first/plain and total correct at least original 035.",
                  safeguards="For each budget JSON must hold each of the six frozen groups against records-first/plain and hold business and identity totals against original 035. The paired two-state correct count for same/different, same/insufficient and same/withdrawn must each hold versus plain.",
                  retention="All scoped facts, actual root and scope, options and frozen signed input controls must be unchanged across the three retrieval arms, including literal newlines of text recovered from JSON. All draws remain in the denominator; a refused or truncated call scores zero.",
                  evidence="Record both paired directions and denominators, decoded source bytes, measured usage, original versus baseline, plain versus baseline and JSON versus all comparators. Four counterfactual worlds per domain use identical entity identifiers, question and option rotation.",
                  scope="Development screen only. A pass makes a separately qualified candidate eligible for consideration; no package, promotion or formal acceptance is generated by this screen."))
    assert not (BASE/"review.json").exists()
    write(commit,wire(commitment))
    return ref(commit)


if __name__=="__main__": print(register())
