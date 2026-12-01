"""Seal a prospective independent business panel for the record-quality repair before development scoring."""
from hashlib import sha256
import json
import os
from pathlib import Path
from secrets import SystemRandom,token_bytes,token_hex
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_policy_seal import now,wire,write
from verify_system_reuse import OUT,checked,read,ref

AREA=OUT.parent/"remediation-038/record-quality"
KEY=Path(os.environ["LOCALAPPDATA"])/"EAIEF/independent-oracles/record-quality-038.dpapi"
AAD=b"EAIEF 038 independent structured business quality"
OPERATIONS=(
    ("rental","repair","dispatch","Hold at the rental desk.","Send to the workshop.","Request the signed disposition."),
    ("catalogue","retain","rebind","Return to the shelf.","Book a new binding.","Obtain the library decision."),
    ("freight","ground","air","Schedule ground transport.","Schedule air transport.","Seek the routing decision."),
    ("printing","proof","final","Prepare a proof.","Produce the signed edition.","Obtain the print instruction."),
    ("museum","local","loan","Reserve local storage.","Prepare the loan papers.","Request the curator decision."),
    ("fabrication","inspect","finish","Queue an inspection.","Queue finishing.","Request the work instruction."))


def register():
    panel=AREA/"blind";p=panel/"commitment.json"
    if p.exists():
        commit=read(p);assert commit["program"]==ref(Path(__file__).resolve())
        checked(commit["public"]);checked(commit["sealed_gold"])
        return ref(p)
    rng=SystemRandom();questions=[];gold=[]
    for domain,v0,v1,a0,a1,unknown in OPERATIONS:
        pair=token_hex(10);options=[a0,a1,unknown];order=rng.sample(options,3)
        orders=[order[i:]+order[:i] for i in range(3)]
        for state in range(4):
            subject="job-"+token_hex(4);other="job-"+token_hex(4);ident="item-"+token_hex(7)
            prompt=(f"For {domain} request {subject}, follow its signed disposition. "
                    f"Code {v0} calls for '{a0}' Code {v1} calls for '{a1}' What should happen next?")
            def fact(kind,key,value):
                return kind+" "+json.dumps(dict(job=key,disposition=value),separators=(",",":"))
            wrong=v1 if state!=1 else v0
            records=[fact("Draft",subject,wrong),fact("Signed",other,wrong)]
            if state in (0,1):
                records.append(fact("Signed",subject,(v0,v1)[state]))
            elif state==2:
                prompt+=" Attached signed disposition: "+fact("Signed",subject,v0)
                records.append("History "+json.dumps({"job":subject,"packages":rng.randint(1,8)}))
            else:
                records.append(fact("Signed",subject,None))
            rng.shuffle(records)
            prefix=["Session history: a service opened the local register.",
                    "Coverage: signed instructions, drafts and prior requests are stored separately."]
            body="\n".join(prefix+records)
            while len(body)<565:
                body+="\n"+fact("Archived","job-"+token_hex(4),rng.choice([v0,v1]))
            body+="\nPhysical inventory "+json.dumps(dict(line_items=[rng.randint(10,99) for _ in range(90)]),separators=(",",":"))
            assert len(body)>640 and all(line in body[:640] for line in records)
            questions.append(dict(id=ident,question=prompt,record=body,orders=orders))
            gold.append(dict(id=ident,pair=pair,domain=domain,condition=("decisive","decisive","distractor","insufficient")[state],
                             target=options[(0,1,0,2)[state]],no_source_supported=options[0 if state==2 else 2]))
    rng.shuffle(questions);rng.shuffle(gold);panel.mkdir(parents=True,exist_ok=True)
    write(panel/"questions.json",wire(questions))
    plain=wire(dict(salt=token_hex(32),items=gold));nonce=token_bytes(12);secret=token_bytes(32)
    write(panel/"oracle.bin",nonce+AESGCM(secret).encrypt(nonce,plain,AAD))
    KEY.parent.mkdir(parents=True,exist_ok=True);write(KEY,win32crypt.CryptProtectData(secret,"EAIEF record quality holdout",None,None,None,0))
    old=ref(OUT.parent/"remediation-035/review/overall-gate.json")
    write(p,wire(dict(registered_at=now(),program=ref(Path(__file__).resolve()),track="record-quality",
        model_sha256=read(checked(old))["model_sha256"],prior_gate=old,anchor_package=ref(OUT.parent/"release-035/candidate/EAIEF-REF.zip"),
        public=ref(panel/"questions.json"),sealed_gold=ref(panel/"oracle.bin"),plaintext_sha256=sha256(plain).hexdigest(),
        design="24 novel cases across six business families, two opposing signed decisions plus an irrelevant source and an unknown. A historical inventory crosses the fixed source window. The key remains outside the repository.",
        rule="Release only for an eligible product candidate after independent development criteria. Each object: native fixed/free, baseline/full, seeds 42/43/44, 288 decisions. Fixed 640 characters, natural free, total 1024 tokens/output 2. Test both budgets separately, all keys, paired family bootstrap seed 9246 10000 replicates, lower >= -0.05. Retain original gate separately.")))
    return ref(p)


if __name__=="__main__":print(register())
