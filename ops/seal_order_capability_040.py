"""Commit fresh source-sensitive business decisions for the isolated 036/7B candidate."""
from hashlib import sha256
import json
import os
from pathlib import Path
from secrets import SystemRandom,token_bytes,token_hex
import sys

import win32crypt
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_policy_seal import now,wire,write
from verify_system_reuse import OUT,checked,read,ref

AREA=OUT.parent/"remediation-040/order-capability"
PANEL=AREA/"transfer/blind"
KEY=Path(os.environ["LOCALAPPDATA"])/"EAIEF/independent-oracles/order-040.dpapi"
AAD=b"EAIEF 036 7B cleared action benchmark 040"
FAMILIES=(
    ("typesetting","Print this edition.","Return it to prepress.","Ask for release status."),
    ("sound mastering","Publish the mastered track.","Return for editing.","Query the log."),
    ("museum cataloguing","Publish this entry.","Return this entry to the cataloguer.","Ask."),
    ("textile inspection","Ship.","Send the inspected roll back.","Request the release decision."),
    ("seed catalogue","List the batch.","Return the batch.","Request its recorded disposition."),
    ("animation","Export the sequence.","Return it for another production review.","Check clearance."))


def register():
    target=PANEL/"commitment.json"
    if target.exists():
        prior=read(target);assert prior["program"]==ref(Path(__file__).resolve())
        checked(prior["public"]);checked(prior["sealed_gold"]);return ref(target)
    selection=ref(AREA.parent/"layout/development-selection.json")
    assert read(checked(selection))["selected"]=="data_rows_first_extended"
    rng=SystemRandom();questions=[];gold=[]
    for domain,allow,return_to_owner,ask in FAMILIES:
        family=token_hex(9);base=rng.sample([allow,return_to_owner,ask],3)
        orders=[base[n:]+base[:n] for n in range(3)]
        for i,condition in enumerate(("decisive","decisive","distractor","insufficient")):
            job,other=("lot-"+token_hex(4) for _ in range(2))
            ident="decision-"+token_hex(7)
            q=(f"For {domain} job {job}, a signed disposition of clear calls for '{allow}' and return calls for '{return_to_owner}'. "
               "When a signed disposition is unavailable, seek its status. Select the appropriate action for this job.")
            state=("clear","return","clear","pending")[i]
            def row(kind,who,status):
                return kind+" "+json.dumps(dict(job=who,state=status),separators=(",",":"))
            actual=row("Signed disposition",job,state)
            opposite="return" if state=="clear" else "clear"
            rows=[row("Proposed disposition",job,opposite),row("Signed disposition",other,opposite),row("Technical inspection",job,"passed")]
            if condition=="distractor":q+=" The request includes "+actual
            else:rows.append(actual)
            rng.shuffle(rows)
            body="Session history: local review.\nCoverage: inspection and disposition logs.\n"+"\n".join(rows)
            assert len(body)<640
            while len(body)<825:body+="\n"+row("Archived check","lot-"+token_hex(4),rng.choice(("passing","sampled")))
            questions.append(dict(id=ident,question=q,record=body,orders=orders))
            answer=(allow,return_to_owner,allow,ask)[i]
            gold.append(dict(id=ident,pair=family,domain=domain,condition=condition,target=answer,no_source_supported=allow if condition=="distractor" else ask))
    rng.shuffle(questions);rng.shuffle(gold);PANEL.mkdir(parents=True,exist_ok=True)
    write(PANEL/"questions.json",wire(questions))
    plain=wire(dict(salt=token_hex(32),items=gold));nonce=token_bytes(12);secret=token_bytes(32)
    write(PANEL/"oracle.bin",nonce+AESGCM(secret).encrypt(nonce,plain,AAD))
    KEY.parent.mkdir(parents=True,exist_ok=True);write(KEY,win32crypt.CryptProtectData(secret,"EAIEF order transfer",None,None,None,0))
    descriptor=ref(OUT.parent/"remediation-037/model-capability/trial-weight-registration.json")
    write(target,wire(dict(registered_at=now(),track="order-capability",program=ref(Path(__file__).resolve()),
        candidate=ref(OUT.parent/"release-036/candidate/EAIEF-REF.zip"),model_sha256=read(checked(descriptor))["assets"]["weights"],
        selection=selection,descriptor=descriptor,public=ref(PANEL/"questions.json"),sealed_gold=ref(PANEL/"oracle.bin"),
        plaintext_sha256=sha256(plain).hexdigest(),design="24 new decisions in six independent domains. Three full rotations each. Successful inspection, proposed decision, and signed current or unrelated job. All decisive source records fit in 640 characters. Missing-status answers deliberately vary in length.",
        rule="Release only after the 036/7B developer screen admits this object and all 288 blinded native observations are sealed. Score original and fresh separately in fixed and free budgets; same paired lower bound -0.05, 10000 cluster resamples seed 9246.")))
    return ref(target)


if __name__=="__main__":print(register())
