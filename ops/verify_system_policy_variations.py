"""Independently commit 12 new synthetic policy regressions, including missing and conflicting authorities."""
from datetime import datetime,timezone
import hashlib,os,sys
from pathlib import Path
from secrets import SystemRandom,token_bytes,token_hex
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,ref
from verify_system_policy_seal import wire,write
BASE=OUT.parent/"evaluation/policy-holdout-002"
FAMILIES=("effective_interval","information_date","site_scope","role_scope","policy_topic","combined_scope")
def run():
    if (BASE/"commitment.json").exists():print(ref(BASE/"commitment.json"));return
    BASE.mkdir(parents=True);rng=SystemRandom();public=[];gold=[];letters=list(range(4))*3;rng.shuffle(letters)
    topics=("travel","maintenance","visitor","print","survey","delivery","filing","badge","courier","meeting","dispatch","receipt")
    order=list(range(12));rng.shuffle(order)
    for i,num in enumerate(order):
        day=rng.randrange(90,190);kind=FAMILIES[i//2];topic=topics[num];site,other=rng.sample(["Pine","Reed","Ash","Elm"],2);role,another=rng.sample(["coordinator","assistant","lead","clerk"],2);code=token_hex(4)
        destinations=rng.sample(["the fern desk","the river desk","the dawn desk","the elm desk","the west desk","the north desk","the oak desk","the stone desk"],4)
        docs=[]
        for j,text in enumerate(destinations):
            docs.append(dict(id="memo-"+token_hex(3),revision=rng.randrange(1,5),site=site,role=role,topic=topic,valid_from=day-3,valid_to=day+3,known_at=day-4,text="File the "+topic+" record with "+text+"."))
        # Two boundary cases per family vary the prior panel's identifiers, stations and question template.
        if kind=="effective_interval":
            docs[1].update(id=docs[0]["id"],revision=docs[0]["revision"]+1);docs[0]["valid_to"]=day
            docs[1]["valid_from"]=day if i%2==0 else day+1
            docs[2]["site"]=other;docs[3]["role"]=another
        elif kind=="information_date":
            docs[1].update(id=docs[0]["id"],revision=docs[0]["revision"]+1,known_at=day+1)
            docs[2]["known_at"]=day+1;docs[3]["known_at"]=day+2
            if i%2:docs[2]["known_at"]=day
        elif kind=="site_scope":
            for j in (1,2,3):docs[j]["site"]=other
            if i%2:docs[0]["site"]=other
            else:docs[0]["role"]="*"
        elif kind=="role_scope":
            for j in (1,2,3):docs[j]["role"]=another
            if i%2:docs[3]["role"]=role
            else:docs[0]["site"]="*"
        elif kind=="policy_topic":
            for j in (1,2,3):docs[j]["topic"]="supplies"
            if i%2:docs[0]["topic"]="supplies"
        else:
            docs[0]["site"]="*";docs[1]["role"]=another;docs[2]["known_at"]=day+1;docs[3]["valid_to"]=day
            if i%2:docs[1]["role"]=role
        eligible=[d for d in docs if d["site"] in ("*",site) and d["role"] in ("*",role) and d["topic"]==topic and d["known_at"]<=day and d["valid_from"]<=day<d["valid_to"]]
        answer=next((dest for dest in destinations if len(eligible)==1 and eligible[0]["text"].endswith(dest+".")),"request clarification")
        options=[answer]+rng.sample([x for x in [*destinations,"request clarification"] if x!=answer],3)
        if answer!="request clarification" and "request clarification" not in options:options[3]="request clarification"
        options.remove(answer);options.insert(letters[i],answer);rng.shuffle(docs);tid="variation-"+code
        public.append(dict(id=tid,stratum=kind,question=f"At {site} on day {day}, where should the {role} file the {topic} record? If no applicable rule or if the applicable rules disagree, request clarification.",options=options,as_of=day,site=site,role=role,topic=topic,documents=docs))
        gold.append(dict(id=tid,stratum=kind,letter="ABCD"[letters[i]],applicable=sorted([[v["id"],v["revision"]] for v in eligible])))
    rng.shuffle(public);gold.sort(key=lambda x:x["id"]);plain=wire(dict(rows=gold,salt=token_hex(32)))
    key=token_bytes(32);nonce=token_bytes(12);write(BASE/"questions.json",wire(public));write(BASE/"sealed-oracle.bin",nonce+AESGCM(key).encrypt(nonce,plain,b"EAIEF synthetic policy holdout 002"))
    keyfile=Path(os.environ["LOCALAPPDATA"])/"EAIEF/independent-oracles/policy-holdout-002.dpapi"
    write(keyfile,win32crypt.CryptProtectData(key,"EAIEF second policy holdout",None,None,None,0))
    obj=dict(revision="CR-F2-005",registered_at=datetime.now(timezone.utc).isoformat(),panel=ref(BASE/"questions.json"),compiler=ref(Path(__file__).resolve()),oracle_ciphertext=ref(BASE/"sealed-oracle.bin"),oracle_plaintext_sha256=hashlib.sha256(plain).hexdigest(),population=12,strata=6,support="12 additional ordinary fictional routing cases, 2 per scope class. No matching or contradictory records yield clarification. Numeric IDs and revisions are distinct dimensions; validity is half-open and late information is unavailable. Same source may have two revisions. 12-case installation/regression findings preserve their own denominator.",custody="Gold retained by independent program and released after both ordinary product arms are frozen.")
    write(BASE/"commitment.json",wire(obj));print(ref(BASE/"commitment.json"))
if __name__=="__main__":run()
