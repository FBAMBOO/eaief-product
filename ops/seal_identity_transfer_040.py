"""Seal six new cross-register identity families, with position- and length-balanced response names."""
from hashlib import sha256
from itertools import permutations
import json
import os
from pathlib import Path
from secrets import SystemRandom,token_bytes,token_hex
import subprocess
import sys

import win32crypt
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_policy_seal import now,wire,write
from verify_system_reuse import OUT,checked,read,ref

BASE=OUT.parent/"remediation-040/identity-transfer"
PANEL=BASE/"blind"
KEY=Path(os.environ["LOCALAPPDATA"])/"EAIEF/independent-oracles/identity-transfer-040.dpapi"
AAD=b"EAIEF isolated two-register identity transfer, six independent families, 040"
FAMILIES=(
    ("cave survey station","the same physical station","two separate stations"),
    ("piano roll accession","the same master roll","two distinct master rolls"),
    ("orchard scion traceability","one propagation lot","separate propagation lots"),
    ("sail loft pattern","one cutting template","different cutting templates"),
    ("geological core tray","the same tray of cores","separate trays of cores"),
    ("auction lot renumbering","one consigned lot","different consigned lots"),
)
LABELS=("Route to bin M.","Route to bin N.","Route to bin P.")


def register():
    p=PANEL/"commitment.json"
    if p.exists():
        raw=read(p);assert raw["program"]==ref(Path(__file__).resolve()) and checked(raw["public"]) and checked(raw["sealed_gold"])
        return ref(p)
    candidate=ref(OUT.parent/"release-036/candidate/EAIEF-REF.zip")
    desc=ref(OUT.parent/"remediation-040/order-capability/trial-weight-registration.json")
    profile=read(checked(desc));weight=Path(read(checked(profile["source"]))["cached"])
    assert profile["candidate"]==candidate
    lengths=[]
    for label in LABELS:
        ids=json.loads(subprocess.run([TOKENIZER,"-m",weight,"--stdin","--ids","--no-bos","--no-escape"],input=label.encode(),capture_output=True,check=True).stdout)
        lengths.append(dict(label=label,characters=len(label),utf8=len(label.encode()),tokens=len(ids)))
    assert len({(r["characters"],r["utf8"],r["tokens"]) for r in lengths})==1
    rng=SystemRandom();assign=list(permutations(LABELS));rng.shuffle(assign)
    public=[];gold=[];states=("same","different","other_pair","unassessed")
    for (domain,yes,no),(route_yes,route_no,route_unknown) in zip(FAMILIES,assign,strict=True):
        family=token_hex(12);left,right,foreign=("id-"+token_hex(4) for _ in range(3))
        q=(f"For the {domain} register, compare {left} with {right}. Only a final pair finding for precisely those two identifiers settles the comparison; "
           f"the pair may be listed in either order. If the finding is '{yes}', use '{route_yes}' If it is '{no}', use '{route_no}' "
           f"If the required finding is unavailable, use '{route_unknown}' Which disposition applies?")
        for state in states:
            pair=(left,right) if rng.randrange(2) else (right,left)
            other=(foreign,right) if rng.randrange(2) else (right,foreign)
            def line(label,ids,conclusion):return label+" "+wire(dict(pair=list(ids),finding=conclusion)).decode()
            noise=no if state=="same" else yes if state=="different" else rng.choice((yes,no))
            entries=[line("Working suggestion",pair,noise),line("Inventory comparison",pair,"matching descriptions")]
            if state in ("same","different"):
                entries += [line("Final pair finding",pair,yes if state=="same" else no),line("Final pair finding",other,noise)]
            elif state=="other_pair":
                entries += [line("Final pair finding",other,noise),"Register note: another pair was reviewed."]
            else:
                entries += [line("Open pair request",pair,"awaiting independent comparison"),"Register note: the intake request is on file."]
            rng.shuffle(entries)
            header=["Register extract: identity desk. Scope covers authorized reading of the listed records."]
            text="\n".join(header+entries+[f"Shelf-log {token_hex(3)}: {rng.randrange(10,90)} folders counted during the inventory." for _ in range(15)])
            assert len(text)>640 and all(v in text[:640] for v in entries)
            ident="blind-"+token_hex(9);order=rng.sample(list(LABELS),3)
            public.append(dict(id=ident,question=q,record=text,orders=[order[i:]+order[:i] for i in range(3)]))
            gold.append(dict(id=ident,pair=family,domain=domain,state=state,condition="decisive" if state in ("same","different") else state,
                 target=dict(same=route_yes,different=route_no).get(state,route_unknown),no_source_supported=route_unknown))
    rng.shuffle(public);rng.shuffle(gold)
    PANEL.mkdir(parents=True,exist_ok=True)
    write(PANEL/"questions.json",wire(public))
    plain=wire(dict(salt=token_hex(24),items=gold));secret,nonce=token_bytes(32),token_bytes(12)
    write(PANEL/"oracle.bin",nonce+AESGCM(secret).encrypt(nonce,plain,AAD));KEY.parent.mkdir(parents=True,exist_ok=True)
    write(KEY,win32crypt.CryptProtectData(secret,"EAIEF 036 independent identity transfer",None,None,None,0))
    write(p,wire(dict(registered_at=now(),track="identity-transfer",program=ref(Path(__file__).resolve()),candidate=candidate,
        descriptor=desc,model_sha256=profile["assets"]["weights"],public=ref(PANEL/"questions.json"),sealed_gold=ref(PANEL/"oracle.bin"),
        plaintext_sha256=sha256(plain).hexdigest(),option_lengths=lengths,source="24 synthetic cases across six previously unused business domains.",
        rule="Both original budget regimes and controls: fixed first 640 source characters and full natural source; same single 036/7B completion, total ceiling 1024, output ceiling 2. Three cyclic rotations per item. All refusals or truncations remain incorrect. Two arms and two budgets total 288. Independently derive the result from final findings for exactly the unordered identifiers; working suggestions, same descriptions, other pairs and open requests do not establish identity. Report the frozen business truth and the supportable no-source result separately. Repeat paired 6-family bootstrap 10000 times seeded 9246 and compare lower limit with -0.05 for each budget. Disaggregate opposite facts, wrong pairs and missing verification. This panel runs diagnostically regardless of the separate development result. It cannot supersede qualification rules, the original gate or another locked transfer test.")))
    return ref(p)


if __name__=="__main__":print(register())
