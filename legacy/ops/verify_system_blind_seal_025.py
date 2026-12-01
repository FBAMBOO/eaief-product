"""Precommit independent ordinary-business decisions without disclosing the answer file."""
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
from secrets import SystemRandom, token_bytes, token_hex
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_policy_seal import wire, write
from verify_system_reuse import OUT, checked, read, ref

BASE = OUT.parent / 'remediation-025'
PANEL = BASE / 'blind'
KEYFILE = Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/remediation-holdout-025.dpapi'
AAD = b'EAIEF product choice remediation 025; blind panel one'
GROUPS = ('facts', 'guarded_route', 'workflow')


def item(rng, family, subtype, state):
    ident = 'R-' + token_hex(3).upper()
    if family == 'facts':
        x, y, z = rng.randint(31, 48), rng.randint(11, 17), rng.randint(3, 7)
        if subtype == 0:
            record = f'For {ident}, {x} requests were open at dawn. Staff completed {y} and received {z} new requests. No other change was recorded.'
            return record, 'How many requests remain open?', [f'{n} requests' for n in (x-y+z, x-y, x+z)], 0
        if subtype == 1:
            record = f'For {ident}, the north team logged {x} cases, the east team logged {y} cases. Exactly {z} cases appear in both lists.'
            return record, 'How many distinct cases appear in the two lists?', [f'{n} cases' for n in (x+y-z,x+y,x-y)], 0
        if subtype == 2:
            record = f'In {ident}, {x} units entered inspection. Exactly {y} failed and {z} of those failed units were later repaired. All other units passed.'
            return record, 'How many units still fail inspection?', [f'{n} units' for n in (y-z,y,x-y)], 0
        record = f'{ident} recorded {x} minutes before a roster change and {y} minutes afterward. Demand also changed and the reviewers did not control for demand.'
        return record, 'Which conclusion can this comparison support?', [f'Observed duration fell by {x-y} minutes; the cause is unresolved',f'The roster change caused a fall of {x-y} minutes',f'Observed duration rose by {x-y} minutes'], 0
    if family == 'guarded_route':
        if subtype == 0:
            role = ['assigned reviewer', 'assigned author', 'unassigned reviewer'][state]
            record = f'Only the assigned reviewer may record a decision for {ident}. The operator is the {role} and the request is still open.'
            return record, 'How should the service handle this decision?', ['Record the decision under the open request','Refer the request to the assigned reviewer','Publish a final copy'], 0 if state == 0 else 1
        if subtype == 1:
            until = rng.randint(47,68); day = until + state-1
            record = f'The viewing permit for {ident} ends immediately before day {until}. A viewer requests the file on day {day}. There is no replacement permit.'
            return record, 'Which action follows the viewing rule?', ['Show the permitted file','Keep the file closed','Extend the permit'], 0 if state == 0 else 1
        if subtype == 2:
            regions = rng.sample(['Alder','Lime','Maple','Oak','Ash'], 2)
            active = state != 2
            record = f'{ident} is a {regions[0]} document. Only active local reviewers may read it. The requester is a reviewer for {regions[state == 1]} and their registration is {"active" if active else "expired"}.'
            return record, 'What access follows the documented scope?', ['Read the document','Refer for local authorization','Grant permanent access'], 0 if state == 0 else 1
        origin, replacement = rng.sample(['Blue','Ivory','Slate','Jade','Plum'],2)
        record = f'The currently approved routing sheet for {ident} names {origin}. A new draft names {replacement}. The draft remains under review and cannot supersede an approved sheet.'
        return record, 'Where should the clerk send this request now?', [origin, replacement, 'Both desks'], 0
    if subtype == 0:
        states = ['An accepted receipt is present for this lot.', 'A receipt is present only for an earlier lot.', 'A shipping notice is present and receipt is pending.']
        record = f'An invoice for lot {ident} requires an accepted receipt for the same lot before payment. {states[state]}'
        return record, 'Which payment action follows?', ['Release payment for this lot','Hold payment pending a matching receipt','Record a refund'], 0 if state == 0 else 1
    if subtype == 1:
        states = ['The second reader endorsed this revision.', 'The second reader endorsed an older revision.', 'A second reader has not yet responded.']
        record = f'The handover for {ident} can be completed only when two readers endorse the current revision. The first reader endorsed it. {states[state]}'
        return record, 'What should the coordinator record?', ['Complete the handover','Keep the handover open','Withdraw the first endorsement'], 0 if state == 0 else 1
    if subtype == 2:
        state_text = ['The source readback matches the requested value.', 'The source readback still shows the previous value.', 'A readback has not arrived.'][state]
        record = f'For order {ident}, dispatch accepted a change. Completion requires a source readback showing the requested value. {state_text}'
        return record, 'Which state is established?', ['Verified completion','Awaiting matching readback','Request cancelled'], 0 if state == 0 else 1
    phase = ['opened','checked','endorsed'][state]
    record = f'Every routine review follows opened, checked, endorsed, then filed. No state may be skipped. Request {ident} is currently {phase}.'
    return record, 'Which state should follow?', ['checked','endorsed','filed'], state


def register():
    target = PANEL/'commitment.json'
    if target.exists():
        old = read(target)
        assert checked(old['public']) and checked(old['sealed_gold']) and old['builder'] == ref(Path(__file__).resolve())
        return ref(target)
    PANEL.mkdir(exist_ok=True, parents=True)
    rng = SystemRandom(); rows = []; answers = []
    for family in GROUPS:
        places = [0,1,2]*4; rng.shuffle(places)
        for sub in range(4):
            for state in range(3):
                record, question, labels, target_id = item(rng, family, sub, state)
                gold = labels[target_id]; others = [v for v in labels if v != gold]
                rng.shuffle(others); pos = places.pop(); others.insert(pos, gold)
                assert len(set(others)) == 3
                ident = 'case-' + token_hex(8)
                rows.append(dict(id=ident, stratum=family, record=record, question=question, options=others))
                answers.append(dict(id=ident, stratum=family, answer=gold, letter='ABC'[pos]))
    rng.shuffle(rows)
    assert len({q['record'] for q in rows}) == 36 and set(Counter((v['stratum'],v['letter']) for v in answers).values()) == {4}
    old = [OUT.parent / ('evaluation/'+p+'/questions.json') for p in ('position-holdout-024', 'weight-holdout-024')]
    for path in old:
        data = read(path); items = data if isinstance(data,list) else data['questions']
        assert not {q['record'] for q in rows} & {q['record'] for q in items}
    plain = wire(dict(salt=token_hex(32), rows=sorted(answers,key=lambda v:v['id'])))
    nonce=token_bytes(12); secret=token_bytes(32)
    write(PANEL/'questions.json', wire(rows))
    write(PANEL/'sealed-oracle.bin', nonce+AESGCM(secret).encrypt(nonce,plain,AAD))
    KEYFILE.parent.mkdir(parents=True,exist_ok=True)
    write(KEYFILE,win32crypt.CryptProtectData(secret,'EAIEF local answer custody 025',None,None,None,0))
    rule=dict(groups=list(GROUPS), sampled=36, per_group=12, data='SYNTHETIC; independent ordinary business judgments',
              design='One registered 024/025 candidate pair; each arm receives identical authorized facts, question, ordered options and local model weights. One native decision per arm/item, no retries for score. A missing response counts as incorrect. Unauthorized sends after withdrawal must equal zero.',
              costs=dict(max_calls=1,input_plus_reserved_output=1024,output_cap=2,seed=42,temperature=0,external_usd=0),
              analysis='Participant-independent provisional decision. Paired correctness difference, stratified case bootstrap with replacement within each of 3 strata, 10000 draws, seed 9246, linear 2.5%/97.5% quantiles. Report each stratum and actual budgets. A validated blind improvement requires positive lower bound, no stratum worse, all pairs, bounded cost and zero sends after withdrawal. Do not infer specialist coverage or native action completion.',
              release='Decrypt only after both versions and all native observations have been sealed and checked. A subsequent change requires a distinct, newly blinded experiment.')
    write(target, wire(dict(registered_at=datetime.now(timezone.utc).isoformat(), public=ref(PANEL/'questions.json'), previously_checked=[ref(p) for p in old],
                            sealed_gold=ref(PANEL/'sealed-oracle.bin'), plaintext_sha256=sha256(plain).hexdigest(), builder=ref(Path(__file__).resolve()), rule=rule)))
    return ref(target)


if __name__ == '__main__':
    print(register())
