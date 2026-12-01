"""Measure both proposed receipt checks on known old examples, without reading either blind answer set."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

SELF=Path(__file__).resolve()
sys.path.insert(0,str(SELF.parent))
from run_claim_replay_042 import AREA,TRIAL,historical
from run_claim_delivery_transfer_042 import BASE
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable


def witness_matches(witness,proof):
    """The product returns a locator. The independent proof includes the finding recovered from that line."""
    locator=('source','evidence','snapshot','root','line','line_sha256','subjects')
    return all(witness.get(k)==proof[k] for k in locator) and ('finding' not in witness or witness['finding']==proof['finding'])


def completion(response,cap):
    content=response.get('content');n=response.get('tokens_predicted')
    return (content in ('A','B','C') and response.get('truncated') is False and type(n) is int and 0<n<=cap)


def run():
    original=ref(OUT.parent/'remediation-041/original/end.json');old=ref(TRIAL/'001/end.json')
    prior=read(checked(read(checked(old))['registration']));raw=historical(prior['historical_036']);summary=Counter()
    for mode,config in read(checked(original))['regimes'].items():
        for pin in config['rows']:
            with closing(sqlite3.connect(checked(pin).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
                for blob,h in db.execute('select raw,sha256 from cells'):
                    assert sha256(blob).hexdigest()==h;a=json.loads(blob)['delivery']['response']
                    summary['original_real_'+a['stop_type']]+=1;summary['original_complete']+=int(completion(a,2))
    for v in ('036','041'):
        if v=='041':raw.update(historical([prior['changed_041']]))
        file=TRIAL/f'001/return-{v}.jsonl'
        for l in file.read_bytes().splitlines():
            value=json.loads(l);k=tuple(value[n] for n in ('id','mode','arm','seed'));r,h=raw[k]
            ans=r['delivery']['response'];verdict=value['returned']['claim_verification'];assert value['raw_row']==h
            summary['identity_real_'+ans['stop_type']]+=1;summary['identity_complete']+=int(completion(ans,2))
            if verdict['status']!='verified':continue
            q,=r['documents'];w,=verdict['witnesses'];line=q['text'].splitlines()[w['line']-1];b=json.loads(line[line.index('{'):])
            record=dict(root=q['root'],source=q['source_ref'],evidence=q['evidence_ref'],snapshot=q['source_snapshot'],line=w['line'],
                        line_sha256=sha256(line.encode()).hexdigest(),subjects=b['pair'],finding=b['finding'])
            assert witness_matches(w,record)
            summary['genuine_returned_verified']+=1
            summary['original_required_returned_finding']+=int(w.get('finding')==b['finding'])
            summary['dereferenced_raw_line_finding']+=1
            assert not witness_matches(dict(w,line_sha256='0'*64),record)
            assert not witness_matches(dict(w,finding='different/unrecognized'),record)
            summary['mutated_digest_and_finding_rejected']+=1
    commissioning=ref(AREA/'independent-delivery-review/after-r3/receiver-status.json')
    cases=read(checked(commissioning))['cases']
    fixture=cases['completion-limit'];assert fixture['raw_fixture']==dict(content='A',stop_type='limit',truncated=False)
    assert fixture['status']=='verified' and cases['prompt-truncated']['status']=='pending_verification'
    assert completion(dict(fixture['raw_fixture'],tokens_predicted=2),2)
    assert not completion(dict(fixture['raw_fixture'],tokens_predicted=3),2) and not completion(dict(fixture['raw_fixture'],tokens_predicted=2,truncated=True),2)
    assert not completion(dict(fixture['raw_fixture'],tokens_predicted=2,content='AB'),2)
    assert summary['original_complete']==288 and summary['identity_complete']==576 and summary['genuine_returned_verified']==summary['dereferenced_raw_line_finding']>0
    assert summary['original_required_returned_finding']==0
    return immutable(BASE/'receipt-contract-known-controls.json',dict(program=ref(SELF),original_native=original,identity_receiver=old,
        actual_ordinary_api_stop_control=commissioning,counts=summary,known_raw_limit_in_these_864=sum(v for k,v in summary.items() if k.endswith('real_limit')),
        independent_limit_check='The completion-limit ordinary HTTP commissioning case supplied a declared fixed native response. A real EOS versus limit frequency is measured separately on archived generations. A complete A/B/C within both caps and truncated=false is the registered format; retain the exact stop reason.'))


if __name__=='__main__':print(run())
