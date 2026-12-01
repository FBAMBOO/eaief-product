"""Seal independent, synthetic transfer cases before testing either proposed model object."""
from hashlib import sha256
import os
from pathlib import Path
from secrets import SystemRandom, token_bytes, token_hex
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_policy_seal import now, wire, write
from verify_system_reuse import OUT, checked, read, ref

BASE = OUT.parent / "remediation-037"
WEIGHTS = {"rendering":"74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db",
           "model-capability":"a96b16179dc6cc9afdf0cf7a96a80c199cbd00b9be207c3465be21cb721cca5e"}
FAMILIES = (
    ("bookbinding", "binding order", "stock", "linen", "paper", "Use the cloth line.", "Use the paper line.", "Request the binding stock."),
    ("pottery", "clay delivery", "finish", "glazed", "matte", "Use the glaze cart.", "Use the matte cart.", "Request the finish record."),
    ("roster", "rehearsal assignment", "room", "cedar", "elm", "Book the cedar stage.", "Book the elm stage.", "Request the assigned room."),
    ("dispatch", "courier collection", "mass", None, None, "Dispatch by bicycle.", "Dispatch by van.", "Obtain the measured mass."),
    ("orientation", "induction group", "attendees", None, None, "Use one session.", "Arrange two sessions.", "Obtain the attendance count."),
    ("coldroom", "chilled goods receipt", "temperature", None, None, "Accept into cold storage.", "Request a condition check.", "Obtain a temperature reading."))


def location(track):
    if track not in WEIGHTS:
        raise ValueError("Unknown trial object")
    return (BASE / track / "blind", Path(os.environ["LOCALAPPDATA"]) / "EAIEF/independent-oracles" / ("transfer-037-"+track+".dpapi"),
            ("EAIEF independent transfer 037 " + track).encode())


def register(track):
    folder, key, aad = location(track)
    commit = folder / "commitment.json"
    if commit.exists():
        prior = read(commit)
        assert prior["program"] == ref(Path(__file__).resolve()) and checked(prior["public"]) and checked(prior["sealed_gold"])
        return ref(commit)
    prior_gate = ref(OUT.parent / "remediation-035/review/overall-gate.json")
    assert read(checked(prior_gate))["model_sha256"] == WEIGHTS["rendering"]
    rng = SystemRandom()
    public, gold = [], []
    for domain, subject, field, left, right, action0, action1, missing in FAMILIES:
        entity, previous, group = ("ref-"+token_hex(4) for _ in range(3))
        limit = rng.randint(8, 17)
        if left is None:
            low, high = str(limit-rng.randint(0,4)), str(limit+rng.randint(1,6))
            rule = f"A {field} of {limit} or below means '{action0}' Above {limit} means '{action1}'"
        else:
            low, high = left, right
            rule = f"For {left}, the procedure is '{action0}' For {right}, it is '{action1}'"
        options = [action0, action1, missing]
        order = rng.sample(options,3)
        orders = [order[i:]+order[:i] for i in range(3)]
        for state, condition in enumerate(("decisive","decisive","distractor","insufficient")):
            ident = "item-"+token_hex(7)
            target = (0,1,0,2)[state]
            question = f"For {subject} {entity}, use its confirmed {field}. {rule} Which disposition is justified?"
            header = ["Session history: a dispatcher opened the shared read-only ledger.",
                      "Coverage: the requested register responded. A draft and an earlier record are also visible."]
            draft = f"Draft for {entity}: {field}={high if state!=1 else low}."
            earlier = f"Confirmed {previous}: {field}={high if state!=1 else low}."
            if state < 2:
                entry = f"Confirmed {entity}: {field}={(low,high)[state]}."
            elif state == 2:
                question += f" The signed request reports: Confirmed {entity}: {field}={low}."
                entry = "Current desk note: row count and staffing were reconciled."
            else:
                entry = f"Confirmed {entity}: {field}=pending."
            material = [draft, earlier, entry]
            rng.shuffle(material)
            text = "\n".join(header + material + [
                f"Closed register {token_hex(3)}: archived {rng.randint(20,90)} items and {rng.randint(2,18)} receipts."
                for _ in range(13)])
            assert len(text)>640 and entry in text[:640]
            public.append(dict(id=ident,question=question,record=text,orders=orders))
            gold.append(dict(id=ident,pair=group,domain=domain,condition=condition,state=state,
                             target=options[target],no_source_supported=options[0 if state==2 else 2]))
    rng.shuffle(public)
    folder.mkdir(parents=True,exist_ok=True)
    write(folder/"questions.json",wire(public))
    plain = wire(dict(salt=token_hex(24),items=gold))
    secret, nonce = token_bytes(32), token_bytes(12)
    write(folder/"oracle.bin",nonce+AESGCM(secret).encrypt(nonce,plain,aad))
    key.parent.mkdir(parents=True,exist_ok=True)
    write(key,win32crypt.CryptProtectData(secret,"EAIEF transfer holdout",None,None,None,0))
    write(commit,wire(dict(registered_at=now(),program=ref(Path(__file__).resolve()),track=track,model_sha256=WEIGHTS[track],
        public=ref(folder/"questions.json"),sealed_gold=ref(folder/"oracle.bin"),plaintext_sha256=sha256(plain).hexdigest(),
        prior_gate=prior_gate,anchor_package=ref(OUT.parent/"release-035/candidate/EAIEF-REF.zip"),
        design="24 unseen cases in six family clusters: two opposite confirmed states, one irrelevant retrieval with a complete request, and one unconfirmed field per family. Mix a draft, a confirmed record for a different identifier, and an attributable current reading. Balance three rotations per state across two actual budgets, 288 native decisions per object. Sealing precedes model outcomes; the two panels have independent cases and private answer custody.",
        rule="One completion, max 1024 total and 2 output tokens. Compare full to matched no retrieval separately per budget, including refusals and truncation in the denominator. Original 24-task rule stays fixed. For transfer use the same -0.05 margin and seed 9246, 10000 paired resamples by business family. Score both opposite states and missing fields separately. Execute as a diagnostic even when original results miss the gate. Never substitute this panel for the original business gate.")))
    return ref(commit)


if __name__=="__main__":
    print(register(sys.argv[1]))
