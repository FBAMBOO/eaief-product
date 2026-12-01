"""Seal a fresh synthetic context panel before predictions or independent business scoring."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from random import Random
from secrets import token_bytes
from tempfile import TemporaryDirectory

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

ROOT = Path(__file__).resolve().parents[1]
PANEL = "Q06-CR004-BLIND-001"
OUT = ROOT / "evidence/reference-revision/20261130/admission" / PANEL
PROFILE = [("transport","approved dispatch limit","boxes"),("service","approved weekly capacity","hours"),
           ("retention","approved retention term","days"),("reporting","approved publication interval","days"),
           ("staffing","approved shift allowance","hours"),("quality","approved sample size","records")]


def pack(obj):
    return json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


def digest(raw):
    return sha256(raw).hexdigest()


def save(folder,name,data):
    raw=data if isinstance(data,bytes) else pack(data)+b"\n"
    with (folder/name).open("xb") as stream:
        stream.write(raw)
    return digest(raw)


def panel(seed):
    rng=Random(seed)
    tasks,labels=[],{}
    for family,field,unit in PROFILE:
        for index in range(8):
            ident=f"{rng.getrandbits(80):020x}"
            scope=f"reference-{family}-{index//2}"
            values=rng.sample(range(11,97),5)
            choices=values[:3]
            answer=choices[index%3]
            rng.shuffle(choices)
            def fact(kind,text,root,**overrides):
                return dict(kind=kind,text=text,root=root,unit=unit,scope=scope,approved=True,
                            tenant="A",known=8,valid_from=8,valid_until=40)|overrides
            items=[fact("value",f"The {field} is {answer} {unit} for {scope}.",f"register/{scope}/r{index+1}"),
                   fact("usage",f"Use the approved {field} in {unit} at the specified time.","policy/active"),
                   fact("value",f"The previous {field} was {values[3]} {unit}.","history",valid_until=12),
                   fact("value",f"Draft value is {values[4]} {unit}.","draft",approved=False),
                   fact("value",f"A separately administered partition uses {values[3]} {unit}.","other",tenant="B"),
                   fact("note","Each register revision has a dated source.","notes"),
                   fact("note","Current source records preserve units and scope.","provenance")]
            for j in range(6):
                items.append(fact("value",f"Another partition uses {rng.randint(11,97)} {unit}.",
                                  f"register/independent-{j}",scope=f"partition-{j}"))
            rng.shuffle(items)
            tasks.append(dict(case=ident,family=family,unit=unit,options=choices,
                 req=dict(tenant="A",scope=scope,trace=ident,epoch=4,as_of=18,required=["value","usage"]),
                 snap=dict(epoch=4,items=items),question=f"Which {field} applies to {scope} now, in {unit}?"))
            labels[ident]="ABC"[choices.index(answer)]
    rng.shuffle(tasks)
    return tasks,labels


def run():
    if OUT.exists():
        evidence=json.loads((OUT/"commitment.json").read_bytes())
        for item in evidence["sealed"].values():
            assert digest((OUT/item["file"]).read_bytes())==item["cipher_sha256"]
        custody=Path(os.environ["LOCALAPPDATA"])/"EAIEF/ReferenceTrialCustody"/PANEL/"custody.bin"
        assert digest(custody.read_bytes())==evidence["custody"]["envelope_sha256"]
        print(PANEL,digest((OUT/"commitment.json").read_bytes()),"sealed")
        return
    custodian=Path(os.environ["LOCALAPPDATA"])/"EAIEF/ReferenceTrialCustody"/PANEL
    custodian.mkdir(exist_ok=False,parents=True)
    seed=token_bytes(32)
    questions,answers=panel(seed)
    identifiers=sorted(answers)
    assert len(questions)==len(answers)==48
    for previous in (ROOT/"evidence/W12-H01").glob("*/opened-labels.json"):
        assert not set(answers).intersection(json.loads(previous.read_bytes()))
    with TemporaryDirectory(dir=OUT.parent,prefix="q06-handoff-") as scratch:
        stage=Path(scratch)/PANEL
        stage.mkdir()
        wrapped,objects={},{}
        for kind,contents in {"questions":questions,"generator-gold":answers}.items():
            key=AESGCM.generate_key(bit_length=256); nonce=token_bytes(12)
            raw=pack(contents); aad=(PANEL+"/"+kind).encode()
            cipher=nonce+AESGCM(key).encrypt(nonce,raw,aad)
            objects[kind]=dict(file=kind+".sealed",sha256=digest(raw),cipher_sha256=save(stage,kind+".sealed",cipher))
            wrapped[kind]=key.hex()
        wrapped["generation_seed"]=seed.hex()
        envelope=win32crypt.CryptProtectData(pack(wrapped),PANEL,None,None,None,1)
        escrow_sha=save(custodian,"custody.bin",envelope)
        protocol=dict(panel=PANEL,producer="Codex /root/formalchange",role="Technical custodian independent of model output generation",
          sealed_at=datetime.now(timezone.utc).isoformat(),data_origin="SYNTHETIC",case_ids=identifiers,
          strata={family:8 for family,_,_ in PROFILE},case_id_overlap_with_open_panels=0,
          generator_sha256=digest(Path(__file__).read_bytes()),sealed=objects,
          custody=dict(locator="%LOCALAPPDATA%/EAIEF/ReferenceTrialCustody/"+PANEL+"/custody.bin",
                       envelope_sha256=escrow_sha,protection="Windows CurrentUser, Queue and Program Standard Answers AES-256-GCM encryption; technology custodian and implementer currently share operating system users."),
          order=["Operational, QA, security and budgetary responsibilities recognize representation, error loss, non-inadmissibility and cost boundaries in this area, with two rating holders and an adjudication.",
                 "The custodian releases the subject; the standard answer is independently approved by a controlled read-only operational expert. Recording the new standard answer digest, independent decision and dispute after validation and confirming receipt before projecting.",
                 "Only for log model, runner, version and budget running, solidified arm-to-arm prediction, real receipt receipt, cost and rejection result.",
                 "Two business scorers will be singled out; there is disagreement over the third function adjudication. The label must be opened to verify the prediction and controlled standard answer."],
          predictions_on_this_panel=0,question_payload_released=False,labels_released=False,
          committed_gold_scope="The answer to the sedentary procedure that has been sealed and preserved; the independent business standard answer, rating and adjudication form separately from the approved duties.")
        pin=save(stage,"commitment.json",protocol)
        roles=["Independent business scorer A","Independent business scorer B","dispute arbitrator","Operational and QA and security responsibilities","budget authority"]
        form=dict(panel=PANEL,commitment_sha256=pin,next_decision="The identification of area representation, independent responsibility, formal loss and testing of the budget will open the floor.",
            proposal=dict(cases=48,strata=6,models=["full","reference","lexical"],hard_atom_retention=1,
              forbidden_delivery=0,local_token_saving=0.15,paired_lower_margin=-0.05,confidence=0.95,
              family_bootstrap_draws=10000,bootstrap_seed=9246,source="Historical reference technology Pre-registration candidate; required confirmation for this operation."),
            independent_roster=[dict(role=r,name=None,scope=None,decision=None,decision_artifact=None) for r in roles],
            required_values={k:None for k in ["Layered representation","Error release loss","Loss and upper limit by error","The correct answer works","Vulnerable boundary",
                "Action/task weight","Model/host priced version versus actual cost cap","Pre-registration to confirm receipt Time and valid window"]})
        save(stage,"threshold-and-role-intake.json",form)
        for role in ("rater-A","rater-B","arbitrator"):
            save(stage,role+".json",dict(panel=PANEL,commitment_sha256=pin,role=role,reviewer=None,
                 statement="(b) Only real differences are filled in.",rows=[
                 {"case":case,"output_sha256":None,"judgment":None,"evidence_ref":None,"reviewed_at":None} for case in identifiers]))
        stage.rename(OUT)
    print(PANEL,pin,"sealed")


if __name__=="__main__":
    run()
