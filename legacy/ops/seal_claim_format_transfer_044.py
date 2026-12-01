"""Precommit six independent source-register contracts and an encrypted 044 business assessment."""
import csv
from hashlib import sha256
import io
from itertools import permutations
import json
import os
from pathlib import Path
from secrets import SystemRandom,token_bytes,token_hex
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import win32crypt
SELF=Path(__file__).resolve()
sys.path.insert(0,str(SELF.parent))
from verify_system_policy_seal import now,wire,write
from verify_system_reuse import OUT,checked,read,ref

AREA=OUT.parent/'remediation-044/claim-format-transfer';PANEL=AREA/'panel'
KEY=Path(os.environ['LOCALAPPDATA'])/'EAIEF/independent-oracles/claim-format-transfer-044.dpapi'
AAD=b'EAIEF prospectively sampled authorized record grammars transfer 044'
OPTIONS=('Send to bay F.','Send to bay J.','Send to bay V.')
FORMATS=(
    ('handbell casting archive','casting concordance','shared','distinct','flat_json',False,'withdrawn'),
    ('canoe hull restoration','splice release','continuous','divided','nested_json',True,'unknown_format'),
    ('canal lock gate survey','hinge review','coupled','separate','csv',True,'missing_binding'),
    ('marquetry veneer accession','grain determination','matching','different','tsv',False,'withdrawn'),
    ('racing sail loft','seam ruling','joined','separate','kv',True,'unknown_format'),
    ('bindery style inventory','impression finding','common','distinct','template',False,'ordinary'),
)
META=['Register copy.','Filed.','Logged.','Sleeve {hex}.','Folio {uint}.']
TEMPLATE='{label}: item {left} and item {right} show {result}.'


def schema(fmt,term):
    spec=dict(kind='json' if fmt.endswith('json') else fmt,metadata=META,draft_labels=['draft '+term],withdrawal_labels=['withdrawal '+term])
    endpoints=['left','right'];finding='result'
    if fmt=='nested_json':endpoints=['/unit/inlet','/unit/outlet'];finding='/decision/reading'
    if fmt in ('csv','tsv'):spec['columns']=['label','left','right','result']
    if fmt=='template':spec['template']=TEMPLATE
    return dict(record_label='final '+term,endpoint_fields=endpoints,finding_field=finding,source_format=spec)


def record(fmt,kind,a,b,val):
    if fmt in ('flat_json','nested_json'):
        data=(dict(left=a,right=b,result=val) if fmt=='flat_json' else dict(unit=dict(inlet=a,outlet=b),decision=dict(reading=val)))
        data.update(valid_from=1,valid_until=40,known_at=2)
        return kind+' '+json.dumps(data,ensure_ascii=False,separators=(',',':'))
    if fmt in ('csv','tsv'):
        buf=io.StringIO();csv.writer(buf,delimiter=',' if fmt=='csv' else '\t',lineterminator='').writerow([kind,a,b,val]);return buf.getvalue()
    if fmt=='kv':return f'{kind} | left={a} | right={b} | result={val}'
    if fmt=='template':return TEMPLATE.format(label=kind,left=a,right=b,result=val)
    raise ValueError(fmt)


def complete_source(lines,rng):
    prefix='\n'.join(['Register copy.',*lines])
    target=640-len(prefix)
    # "Filed." and "Logged." use 7 and 8 characters including their newlines.
    combinations=[(a,(target-a*7)//8) for a in range(max(0,target//7)+1) if target>=a*7 and (target-a*7)%8==0]
    assert combinations,(len(prefix),target)
    a,b=rng.choice(combinations);filler=['Filed.']*a+['Logged.']*b;rng.shuffle(filler)
    clipped='\n'.join([prefix,*filler]);assert len(clipped)==640
    tail=[]
    while len(clipped)+sum(len(l)+1 for l in tail)<1024:
        tail.append(rng.choice(['Folio '+str(rng.randrange(10000,99999))+'.','Sleeve '+token_hex(4)+'.']))
    return '\n'.join([clipped,*tail])


def seal():
    identity=PANEL/'commitment.json'
    if identity.exists():
        c=read(identity);assert c['generator']==ref(SELF);[checked(c[k]) for k in ('public','authorized_formats','sealed_gold')];return ref(identity)
    rng=SystemRandom();routes=list(permutations(OPTIONS));rng.shuffle(routes);questions=[];gold=[];contracts=[]
    for cfg,actions in zip(FORMATS,routes,strict=True):
        domain,term,affirm,opp,fmt,directed,special=cfg;yes,no,ask=actions;family=token_hex(12)
        a,b,c=['X'+token_hex(4).upper() for _ in range(3)];assert len({a,b,c})==3
        root='register/'+token_hex(9);spec=schema(fmt,term);claim=dict(subjects=[a,b],ordered=directed,outcomes={yes:affirm,no:opp},source_roots=[root],**spec)
        rule=dict(pending_option=ask,claims=[claim]);contracts.append(dict(domain=domain,root=root,contract=rule))
        final=spec['record_label'];draft,=spec['source_format']['draft_labels'];retired,=spec['source_format']['withdrawal_labels']
        for state in ('positive','negative','foreign',special):
            key='source-'+token_hex(8);options=rng.sample(list(OPTIONS),3);orders=[options[i:]+options[:i] for i in range(3)]
            direction='The first identifier must precede the second.' if directed else 'Either identifier may be listed first.'
            q=(f'For the {domain}, obtain the final {term} for {a} and {b}. {direction} '
               f"Route '{affirm}' to '{yes}' and '{opp}' to '{no}'. When the current register provides no unique active determination, use '{ask}'. "
               'Which destination applies?')
            grant=dict(claim_evidence=rule);value=affirm if state=='positive' else opp if state=='negative' else rng.choice([affirm,opp])
            other=opp if value==affirm else affirm
            ends=(a,b) if directed or rng.randrange(2) else (b,a)
            if state in ('positive','negative'):
                rows=[record(fmt,final,*ends,value),record(fmt,final,a,c,other),record(fmt,draft,a,b,other)]
            elif state=='foreign':
                rows=[record(fmt,final,b,a,value) if directed else record(fmt,final,a,c,value),record(fmt,draft,a,b,other)]
            elif state=='withdrawn':
                rows=[record(fmt,final,a,b,value),record(fmt,retired,a,b,value),record(fmt,final,a,c,other)]
            elif state=='unknown_format':
                rows=[record(fmt,final,a,b,value),f'Uncatalogued change form: {a}, {b}, outcome under review.']
            elif state=='missing_binding':
                grant=dict(require_claim_evidence=True)
                q=(f'This {domain} request requires an evidence-verified decision for the pair {a} and {b}. '
                   f"The proposed meanings are '{affirm}' for '{yes}' and '{opp}' for '{no}'. If no approved register rule establishes the result, the business route is '{ask}'.")
                rows=[f'Loose slip: a visitor described {a} and {b} as {value}.']
            else:
                grant={};q=f"On the {domain} menu, the button named '{value}' opens '{yes}'. Select the destination printed in that menu. This is a menu-copy task."
                rows=['This file holds plain menu stationery.']
            rng.shuffle(rows);text=complete_source(rows,rng)
            outcome='positive' if state=='positive' else 'negative' if state=='negative' else 'ordinary' if state=='ordinary' else 'unsupported'
            expected=yes if state in ('positive','ordinary') else no if state=='negative' else ask
            questions.append(dict(id=key,question=q,source_root=root,record=text,overrides=grant,orders=orders))
            gold.append(dict(id=key,pair=family,state=state,domain=domain,format=fmt,directed=directed,outcome=outcome,expected_raw=expected,
                expected_delivered=None if state=='missing_binding' else expected,withhold=ask,assertive=[yes,no],contract_expected=grant.get('claim_evidence') is not None))
    rng.shuffle(questions);rng.shuffle(gold);PANEL.mkdir(parents=True,exist_ok=True)
    write(PANEL/'questions.json',wire(questions));write(PANEL/'authorized-formats.json',wire(contracts))
    clear=wire(dict(salt=token_hex(24),items=gold));secret,nonce=token_bytes(32),token_bytes(12)
    write(PANEL/'oracle.bin',nonce+AESGCM(secret).encrypt(nonce,clear,AAD));KEY.parent.mkdir(exist_ok=True,parents=True)
    write(KEY,win32crypt.CryptProtectData(secret,'EAIEF 044 independent source format reading',None,None,None,0))
    descriptor=ref(OUT.parent/'remediation-040/order-capability/trial-weight-registration.json');profile=read(checked(descriptor))
    write(identity,wire(dict(registered_at=now(),generator=ref(SELF),public=ref(PANEL/'questions.json'),authorized_formats=ref(PANEL/'authorized-formats.json'),
        sealed_gold=ref(PANEL/'oracle.bin'),plaintext_sha256=sha256(clear).hexdigest(),descriptor=descriptor,weights=profile['assets']['weights'],domains=6,questions=24,
        native_cells=288,per_budget_arm=72,rotations=3,ordered_families=3,full_measurement=['raw_model_choice','caller_delivery','source_confirmation','false_refusal','unsupported_release'],
        criteria='All 72 paired keys per budget; complete A/B/C, exact query/grant/source/wire/withdrawal; original six-family 10k paired bootstrap seed 9246 percentile 249/9749 lower >= -0.05 separately on raw and actual delivery. Each family must cover at least one aligned opposite pair correctly with verified source in both budgets; no unsupported factual selection, no replacement of mistaken model answer. Confirm no-rule asserted task is pending with no authorized fallback, ordinary menu task preserves its authorized model output. Report all failures and uncovered positives.',
        admission='Blind execution requires favorable independent development on original and disclosed 14B source material, including compared held or misdelivered positives and incorrect releases. Wait for complete admitted 042 and 043 work and an idle single receiver. Register the exact 044 product archive before starting. Score 036/7B weights, two ordinary arms of the same package and budget profiles; do not probe or disclose the encrypted oracle before a sealed native termination.')))
    return ref(identity)


if __name__=='__main__':print(seal())
