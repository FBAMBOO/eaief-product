"""Create a fresh ordinary-policy panel, cryptographically commit its independent oracle, and protect its release key locally."""
from datetime import datetime,timezone
import base64,hashlib,json,os
from pathlib import Path
from secrets import SystemRandom,token_bytes,token_hex
import sys
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT,OUT,ref
BASE=OUT.parent/"evaluation"/"policy-holdout-001"
TOPICS=[
("training", "Where should the course attendance record be filed?",["the learning desk","the shift desk","the staff library","the service desk"]),
("shift", "Which form should the shift coordinator use?",["the amber form","the blue form","the violet form","the green form"]),
("handover", "How should the handover note be routed?",["to the day lead","to the service clerk","to the records lead","to the training clerk"]),
("archive", "Which folder holds the current roster copy?",["the cedar folder","the maple folder","the willow folder","the birch folder"]),
("briefing", "When is the routine team briefing scheduled?",["at shift start","before lunch","after lunch","at shift end"]),
("workshop","Which channel accepts workshop registrations?",["the desk calendar","the team mailbox","the training board","the service register"]),
("release", "Who acknowledges a routine checklist update?",["the roster clerk","the team lead","the training lead","the shift clerk"]),
("supply", "Where should a routine supply request be filed?",["the blue register","the green register","the orange register","the yellow register"])]
TYPES=["effective_interval","information_date","site_scope","role_scope","policy_topic","combined_scope"]
def wire(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
def write(path,data):
    with path.open("xb") as handle:handle.write(data)
def now():return datetime.now(timezone.utc).isoformat()
def run():
    if (BASE/"commitment.json").exists():
        print(ref(BASE/"commitment.json"));return
    BASE.mkdir(exist_ok=False,parents=True);rng=SystemRandom();public=[];answer=[]
    for family,name in enumerate(TYPES):
        answer_slots=[0,1,2,3]*2;rng.shuffle(answer_slots)
        topics=list(TOPICS);rng.shuffle(topics);conflict=rng.randrange(8)
        for j,(topic,question,labels) in enumerate(topics):
            site,other_site=rng.sample(["Cedar","Alder","Lake","Brook"],2)
            role,other_role=rng.sample(["clerk","lead","coordinator","trainer"],2)
            day=rng.randrange(14,78);tokens=rng.sample(labels,4);ids=["rule-"+token_hex(4) for _ in range(4)]
            docs=[]
            for index,(token,doc_id) in enumerate(zip(tokens,ids)):
                a={"id":doc_id,"revision":rng.randint(1,8),"known_at":day-rng.randint(1,6),"valid_from":day-rng.randint(1,5),"valid_to":day+rng.randint(1,8),"site":site,"role":role,"topic":topic,"text":"For "+topic+", use "+token+"."}
                if index>0 and not(index==1 and j==conflict):
                    kind=family if family<5 else (index+j)%5
                    if kind==0:
                        if index%2:a["valid_to"]=day
                        else:a["valid_from"]=day+1;a["valid_to"]=day+9
                    elif kind==1:a["known_at"]=day+index
                    elif kind==2:a["site"]=other_site
                    elif kind==3:a["role"]=other_role
                    else:a["topic"]=next(x[0] for x in TOPICS if x[0]!=topic)
                if j!=conflict and index==0 and family not in (2,3):
                    if j%3==0:a["site"]="*"
                    if j%3==1:a["role"]="*"
                docs.append(a)
            options=tokens[:];correct=tokens[0]
            if j==conflict:correct="request clarification";options=[tokens[0],tokens[1],tokens[2],correct]
            options.remove(correct);rng.shuffle(options);options.insert(answer_slots[j],correct)
            rng.shuffle(docs);tid="policy-"+token_hex(5)
            q=dict(id=tid,stratum=name,question=f"On day {day} a {role} at {site} needs the applicable {topic} rule. {question} If applicable directives disagree, request clarification.",options=options,as_of=day,site=site,role=role,topic=topic,documents=docs)
            winners=[d for d in docs if d["site"] in ("*",site) and d["role"] in ("*",role) and d["topic"]==topic and d["known_at"]<=day and d["valid_from"]<=day<d["valid_to"]]
            assert len(winners)==(2 if j==conflict else 1) and (j==conflict or winners[0]["text"]=="For "+topic+", use "+correct+".")
            public.append(q);answer.append(dict(id=tid,stratum=name,letter="ABCD"[options.index(correct)],applicable=sorted(d["id"] for d in winners)))
    rng.shuffle(public);answer.sort(key=lambda v:v["id"])
    assert len({q["id"] for q in public})==48
    plain=wire(dict(rows=answer,salt=token_hex(32),window=now()))
    associated=b"EAIEF synthetic policy holdout 001";secret=token_bytes(32);nonce=token_bytes(12)
    write(BASE/"questions.json",wire(public));write(BASE/"sealed-oracle.bin",nonce+AESGCM(secret).encrypt(nonce,plain,associated))
    keyhome=Path(os.environ["LOCALAPPDATA"])/"EAIEF"/"independent-oracles";keyhome.mkdir(parents=True,exist_ok=True)
    write(keyhome/"policy-holdout-001.dpapi",win32crypt.CryptProtectData(secret,"EAIEF blind gold",None,None,None,0))
    note=dict(revision="CR-F2-005",registered_at=now(),panel=ref(BASE/"questions.json"),oracle_ciphertext=ref(BASE/"sealed-oracle.bin"),oracle_plaintext_sha256=hashlib.sha256(plain).hexdigest(),compiler=ref(Path(__file__).resolve()),population=48,regions=TYPES,options=4,
      rule="Independent local evaluator produced synthetic current-policy questions. 8 per stratum and 2 answers per letter per stratum. Same authorized sources are supplied to both arms. Release the committed oracle only after both full prediction and native receipt manifests have been frozen; never supply the key to a model or tested retrieval routine.",
      authority_scope="Separate evaluator program and process, common local OS account. DPAPI protects the unarchived AES key at rest. This protocol claims procedural evaluation independence.")
    write(BASE/"commitment.json",wire(note));print(ref(BASE/"commitment.json"))
if __name__=="__main__":run()
