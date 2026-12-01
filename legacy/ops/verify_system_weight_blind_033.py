"""Independently score actual 1.5B native receipts against the new six-family holdout."""
from contextlib import closing
from hashlib import file_digest
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_system_retrieval_blind_031 as scoring
from verify_system_retrieval_gate_033 import inspect
from verify_system_weight_blind_seal_033 import BASE,PANEL,KEY,AAD
from verify_system_weight_gate_033 import WEIGHT,HASH,tokenize
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def solve(q,text,opts):
    lot=re.search(r'LOT-[0-9A-F]{8}',q)[0]
    limit=int(re.search(r'limit is (\d+)',q)[1])
    low,high=re.findall(r'action is "([^"]+)"',q)
    record=re.search('Current instrument reading for '+lot+r': (\d+)',q+'\n'+text)
    expected='Request the current measurement.' if not record else low if int(record[1])<=limit else high
    assert expected in opts
    return expected


def verify():
    run=BASE/'blind-native';seal=ref(run/'end.json');end=read(checked(seal));reg=read(checked(end['registration']))
    commit=read(checked(reg['commitment']));assert commit['public']==reg['public'] and commit['registered_at']<=reg['registered_at']
    primary=ref(BASE/'review/overall-gate.json');initial=read(checked(primary))
    window=read(checked(reg['supplemental_window']));assert initial['model_sha256']==HASH and window['original_commitment']==reg['commitment']
    assert window['registered_at']<=reg['registered_at']
    for key in ('runner','worker','worker_origin','supply','descriptor'):checked(reg[key])
    with WEIGHT.open('rb') as f:assert file_digest(f,'sha256').hexdigest()==reg['weights']==HASH
    questions={q['id']:q for q in read(checked(reg['public']))};assert len(questions)==24
    with closing(sqlite3.connect(checked(reg['source']).as_uri()+'?mode=ro',uri=True)) as db:
        assert dict(db.execute('select id,body from records'))=={k:q['record'] for k,q in questions.items()}
    prior=scoring.inspect_prompt,scoring.native_tokens,scoring.MODEL,scoring.solve
    scoring.inspect_prompt,scoring.native_tokens,scoring.MODEL,scoring.solve=inspect,tokenize,WEIGHT,solve
    try:
        points,costs=scoring.audit_raw(run,'033',reg,end,questions,288)
        gold,released=scoring.reopen_gold(PANEL,KEY,AAD,reg,seal)
        assert set(questions)==set(gold)
        scores,contrasts,details=scoring.summarize(('033',),questions,gold,{'033':points})
        for c in contrasts.values():del c['contrasts']['full_vs_prior']
    finally:scoring.inspect_prompt,scoring.native_tokens,scoring.MODEL,scoring.solve=prior
    return immutable(BASE/'review/blind-fresh.json',dict(program=ref(Path(__file__).resolve()),scorer=ref(Path(scoring.__file__)),candidate=reg['candidates']['033'],
        sealed=seal,registration=end['registration'],model_sha256=HASH,oracle_release=released,primary=primary,supplemental_window=reg['supplemental_window'],
        role='confirmation' if initial['all_noninferior'] else 'diagnostic after failed original gate',costs=costs,scores=scores,comparisons=contrasts,
        all_noninferior=all(c['contrasts']['033_retrieval']['noninferior'] for c in contrasts.values()),items=details))


if __name__=='__main__':print(verify())
