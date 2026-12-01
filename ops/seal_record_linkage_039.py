"""Create an independently sealed transfer set for the separately identified 7B scope-reading trial."""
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

AREA=OUT.parent/"remediation-039/transfer"
PANEL=AREA/"blind"
KEY=Path(os.environ["LOCALAPPDATA"])/"EAIEF/independent-oracles/linkage-039.dpapi"
AAD=b"EAIEF 039 blinded reference linkage"
FAMILIES=(
    ("instrument","calibration","Apply the archived offset.","Measure the new offset.","Request the comparison report."),
    ("illustration","colour profile","Reuse the prior swatch.","Commission a new swatch.","Request the colour comparison."),
    ("cartography","map scale","Reuse the existing grid.","Generate a new grid.","Obtain the survey comparison."),
    ("ceramics","firing schedule","Apply the prior schedule.","Prepare a new schedule.","Request the material comparison."),
    ("weaving","loom settings","Use the archived settings.","Derive replacement settings.","Obtain the yarn comparison."),
    ("staging","lighting cue","Use the prior lighting cue.","Prepare a new lighting cue.","Obtain the stage comparison."))


def register():
    target=PANEL/"commitment.json"
    if target.exists():
        prior=read(target);assert prior["program"]==ref(Path(__file__).resolve())
        checked(prior["public"]);checked(prior["sealed_gold"])
        return ref(target)
    rng=SystemRandom();questions=[];gold=[]
    for domain,topic,yes,no,missing in FAMILIES:
        family=token_hex(10);actions=[yes,no,missing]
        permutation=rng.sample(actions,3);orders=[permutation[i:]+permutation[:i] for i in range(3)]
        for state in range(4):
            older,newer,unrelated=["edition-"+token_hex(4) for _ in range(3)]
            ident="item-"+token_hex(7)
            q=(f"For the {domain} {topic}, decide whether to transfer from {older} to {newer}. "
               f"A signed comparison of this pair marked compatible calls for '{yes}' "
               f"A signed comparison of this pair marked incompatible calls for '{no}' Which disposition is justified?")
            def line(kind,source,target,status):
                return kind+" "+json.dumps(dict(previous=source,current=target,status=status),separators=(",",":"))
            confirmed=line("Signed comparison",older,newer,("compatible","incompatible","compatible","pending")[state])
            opposite="incompatible" if state!=1 else "compatible"
            rows=[line("Suggested comparison",older,newer,opposite),line("Signed comparison",older,unrelated,opposite)]
            if state==2:
                q+=" The request includes "+confirmed
                rows.append("Survey note: baseline equipment and operator were checked.")
            else:rows.append(confirmed)
            rng.shuffle(rows)
            full="\n".join(["Session history: two editions were presented for comparison.",
                            "Coverage: item observations, proposed comparisons and signed comparisons are separate."]+rows)
            while len(full)<850:
                full+="\n"+line("Archive observation","batch-"+token_hex(3),"batch-"+token_hex(3),rng.choice(("stable","measured")))
            assert all(r in full[:640] for r in rows)
            questions.append(dict(id=ident,question=q,record=full,orders=orders))
            gold.append(dict(id=ident,pair=family,domain=domain,condition=("decisive","decisive","distractor","insufficient")[state],
                             target=actions[(0,1,0,2)[state]],no_source_supported=actions[0 if state==2 else 2]))
    rng.shuffle(questions);rng.shuffle(gold);PANEL.mkdir(parents=True,exist_ok=True)
    write(PANEL/"questions.json",wire(questions))
    plain=wire(dict(salt=token_hex(32),items=gold));secret=token_bytes(32);nonce=token_bytes(12)
    write(PANEL/"oracle.bin",nonce+AESGCM(secret).encrypt(nonce,plain,AAD))
    KEY.parent.mkdir(parents=True,exist_ok=True);write(KEY,win32crypt.CryptProtectData(secret,"EAIEF blinded linkage",None,None,None,0))
    descriptor=ref(OUT.parent/"remediation-037/model-capability/trial-weight-registration.json")
    prior=ref(OUT.parent/"remediation-037/model-capability/review/overall-gate.json")
    weight=read(checked(descriptor))["assets"]["weights"];assert read(checked(prior))["model_sha256"]==weight
    write(target,wire(dict(registered_at=now(),track="linkage",program=ref(Path(__file__).resolve()),model_sha256=weight,
        descriptor=descriptor,prior_gate=prior,anchor_package=read(checked(prior))["candidate"],
        public=ref(PANEL/"questions.json"),sealed_gold=ref(PANEL/"oracle.bin"),plaintext_sha256=sha256(plain).hexdigest(),
        design="24 fresh, paired business cases in six unseen domains. Approved opposite facts, irrelevant observations and missing evidence. A signed relation is bound to both versions. Three rotations per question and real fixed/free source budgets.",
        rule="Release only for an eligible 7B product candidate after prospective development screening. Both arms, each budget separately, 72 rows per arm, 1024 total and 2 output tokens. Maintain original 24-task threshold and independent fresh transfer lower >= -0.05 with 10000 paired family resamples seeded 9246.")))
    return ref(target)


if __name__=="__main__":print(register())
