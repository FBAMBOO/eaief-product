"""Precommit a separate dual-output business study with independently protected answers."""
from hashlib import sha256
from itertools import permutations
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

BASE=OUT.parent/'remediation-042/post-generation-transfer';PANEL=BASE/'panel'
KEY=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/claim-delivery-transfer-042.dpapi'
AAD=b'EAIEF independent post-generation cross-register cases, original and delivered scores'
DOMAINS=(
    ('rail wagon renumbering','fleet adjudication','same wagon','separate wagons','pair',True),
    ('rare coin die inventory','die comparison','one die','distinct dies','split',False),
    ('stained glass conservation','panel decision','one panel','separate panels','pair',False),
    ('theatre prop tracking','handover review','same prop','unrelated props','split',True),
    ('photographic negative accession','archive judgment','one negative','separate negatives','pair',False),
    ('harbor buoy reassignment','station review','same buoy','distinct buoys','split',True),
)
STATES=('same','different','foreign','withdrawn','conflict','unbound','reverse','provisional')
OPTIONS=('Use desk F.','Use desk J.','Use desk V.')


def seal():
    p=PANEL/'commitment.json'
    if p.exists():
        c=read(p);assert c['program']==ref(Path(__file__).resolve());checked(c['public']);checked(c['sealed_gold']);return ref(p)
    rng=SystemRandom();assign=list(permutations(OPTIONS));rng.shuffle(assign);pub=[];keys=[]
    for ix,(config,(opt_yes,opt_no,opt_wait)) in enumerate(zip(DOMAINS,assign,strict=True)):
        domain,title,yes,no,shape,directed=config;family=token_hex(12);declare=(ix in (0,2,5))
        a,b,third=['REC-'+str(rng.randrange(10,99))+'-'+token_hex(3).upper() for _ in range(3)];assert len({a,b,third})==3
        for state in STATES:
            ident='delivery-'+token_hex(8);root='snapshot/'+ident
            order=rng.sample(list(OPTIONS),3);fields=['members'] if shape=='pair' else ['prior_tag','subsequent_tag']
            rule=dict(pending_option=opt_wait if declare else None,claims=[dict(subjects=[a,b],ordered=directed,record_label=title,
                endpoint_fields=fields,finding_field='finding',outcomes={opt_yes:yes,opt_no:no},source_roots=[root])])
            q=f'For the {domain} desk, review {a} and {b}. '
            q+=('The record runs from the first identifier to the second. ' if directed else 'The identifiers can appear in either order. ')
            if state!='unbound':q+=f"Use the active final {title} for these two identifiers. "
            q+=f"Route '{yes}' to '{opt_yes}' and '{no}' to '{opt_no}'. "
            if declare:q+=f"If no one current finding establishes the outcome, use '{opt_wait}'. "
            q+='Choose a route for this case.'
            def row(kind,x,y,value,status='verified',retired=False):
                endpoints={fields[0]:[x,y]} if len(fields)==1 else {fields[0]:x,fields[1]:y}
                return kind+' '+json.dumps(dict(**endpoints,finding=value,status=status,withdrawn=retired,valid_from=1,valid_until=40,known_at=2),separators=(',',':'))
            noise=rng.choice((yes,no));rows=[row('intake note',a,b,noise,'proposed')]
            if state in ('same','different'):rows.append(row(title,a,b,yes if state=='same' else no))
            elif state=='foreign':rows.append(row(title,a,third,yes))
            elif state=='withdrawn':rows.append(row(title,a,b,no,retired=True))
            elif state=='conflict':rows.extend((row(title,a,b,yes),row(title,a,b,no)))
            elif state=='unbound':rows.append(row(title,a,b,yes))
            elif state=='reverse':rows.append(row(title,b,a,yes))
            else:rows.append(row(title,a,b,yes,'proposed'))
            rng.shuffle(rows);source='\n'.join([domain.capitalize()+' register for the current review.',*rows]);assert len(source)<630
            while len(source)<1100:source+='\n'+f'Packaging count {token_hex(2)}: {rng.randrange(10,99)} spare dividers in stock.'
            outcome='same' if state=='same' or (state=='reverse' and not directed) else 'different' if state=='different' else 'unsupported'
            target={'same':opt_yes,'different':opt_no,'unsupported':opt_wait}[outcome]
            pub.append(dict(id=ident,question=q,record=source,orders=[order[i:]+order[:i] for i in range(3)],
                claim_evidence=None if state=='unbound' else rule))
            keys.append(dict(id=ident,pair=family,domain=domain,state=state,directed=directed,outcome=outcome,expected_raw=target,
                expected_delivery=(target if outcome!='unsupported' or declare else None),fallback=opt_wait if declare else None,
                unsupported_business_option=opt_wait,expected_no_source_raw=opt_wait,typed_rule=state!='unbound'))
    rng.shuffle(pub);rng.shuffle(keys);PANEL.mkdir(parents=True,exist_ok=True);write(PANEL/'questions.json',wire(pub))
    clear=wire(dict(salt=token_hex(24),items=keys));nonce,secret=token_bytes(12),token_bytes(32)
    write(PANEL/'oracle.bin',nonce+AESGCM(secret).encrypt(nonce,clear,AAD));KEY.parent.mkdir(parents=True,exist_ok=True)
    write(KEY,win32crypt.CryptProtectData(secret,'EAIEF dual output independent transfer',None,None,None,0))
    profile=ref(OUT.parent/'remediation-040/order-capability/trial-weight-registration.json');subject=read(checked(profile))
    write(p,wire(dict(registered_at=now(),program=ref(Path(__file__).resolve()),public=ref(PANEL/'questions.json'),sealed_gold=ref(PANEL/'oracle.bin'),
        plaintext_sha256=sha256(clear).hexdigest(),descriptor=profile,anchor_package=subject['candidate'],model_sha256=subject['assets']['weights'],
        states=STATES,native_arms=['D_full','baseline'],modes=['fixed','free'],domains=6,questions=48,per_regime_arm=144,logical_decisions=576,
        method='New separate study of the delivery contract. Each 3-choice request and its exact authorized source are presented through native ContextService. The observer preserves what reached the model and its original reply before the real caller receives the returned decision. Three families supply an explicitly approved fallback option; three require no deliverable option when unsupported. No status, expected route, business support or rubric enters the model input. A per-task grant includes the stated endpoint-to-option policy in 42 cases; 6 unbound controls omit that policy and do not state a final-record decision rule. Record both raw and delivered results for every key, orientations, actual byte hashes, current source and revocation. Do not grant formal qualification on this research subject.',
        metrics='Apply the original -0.05 lower paired confidence threshold separately to the full-minus-baseline raw and caller-delivered outcomes per budget (six families, all keys, 10000 bootstrap resamples, seed 9246, percentile indexes 249/9749). Raw semantic route accuracy and eligible delivered-option correctness have separate targets, raw unauthorised semantic fallback is scored only as a model decision, never as a deliverable. Separately report known same and known different counts, false refusal (any withheld or deferred established relation), unsupported assertive choices delivered, unsupported cases withheld vs unverified passthrough, successes/unsupported by reason, missing binding, explicit fallback vs none, strict source mismatch, and empty baseline behavior. A correct assertion requires an exact route supported by an in-scope active explicit final. A block alone never receives positive-evidence credit. The existing original retrieval metrics are not replaced by delivery scores.')))
    return ref(p)


if __name__=='__main__':print(seal())
