"""Passively match existing specialist evidence to the 42 B17 cells and current A11 cases."""
from pathlib import Path
import hashlib
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_business_cards_024 import ROOT, OUT, read, lines, pin, ref, key


def run():
    audit = read(OUT / 'shard-completion-024.json')
    current = audit['run_binding']['candidate']
    assert current == read(OUT / 'installed-reference-024.json')['candidate']
    def pinned(path):
        item = ref(path)
        assert item in audit['run_binding']['raw']
        return item
    source = read(OUT.parent / 'evaluation/business-shards-024/result.json')['cards']['T-AC-11']
    bounded = pinned(OUT / 'business-keys-024/W12-B17.jsonl.gz')
    shards = {key(r): r for r in lines(pin(source['cells']))}
    records = {key(r): r for r in lines(pin(bounded))}
    assert len(shards) == len(records) == 42 and shards.keys() == records.keys()
    per_key = []
    for k in sorted(shards):
        s, r = shards[k], records[k]
        assert s['native'] is None and r['status'] == 'not_run' and r['score']['business_end_to_end'] is None
        assert r['score']['business_source'] is None and r['output_ref'] is None
        per_key.append(dict(task=k[0], variant=k[1], seed=k[2], fixed_model=s['fixed']['trace'],
                            free_model=s['free']['trace'], measured_native=None))
    previous = ref(ROOT / 'evidence/revised-generic/20261130/f4/historical-observations.json')
    history = read(pin(previous))
    assert history['subject'] != current
    pin(history['subject'])
    old = {}
    for case in history['system_cases']:
        if case['id'] not in ('T-AC11-P', 'T-AC11-N', 'T-AC11-R'):
            continue
        rows = []
        for source_ref in case['sources']:
            ref_file = {n: source_ref[n] for n in ('path', 'sha256')}
            raw = pin(ref_file).read_bytes().decode('utf-8').splitlines()
            positions = [item['row'] for item in source_ref['observed_rows']]
            assert positions and all(0 < i <= len(raw) for i in positions)
            rows.append(dict(file=ref_file, row_sha256={i: hashlib.sha256(raw[i-1].encode()).hexdigest() for i in positions}))
        old[case['id']] = dict(subject=history['subject'], original_class=case['original_class'],
                               still_requires_specialist=case['qualified_specialist_record_needed'], sources=rows)
    measured = ref(OUT / 'defensive-controls-024.json')
    scope = read(pin(measured))
    assert scope['run_binding']['candidate'] == current
    assert scope['nodes']['SYS-T-AC11-P']['status'] == scope['nodes']['SYS-T-AC11-N']['status'] == 'PARTIAL'
    retained = scope['previous_r_scope']
    assert retained['status'] == 'PASS' and read(pin(retained['equivalence']))['candidate'] == current
    assert read(pin(retained['review']))['nodes']['SYS-T-AC11-R']['status'] == 'PASS'
    latest = OUT.parent / 'remediation-025/source-acceptance/run-001'
    assert read(latest / 'registration.json')['candidate'] == current
    refs = [r for r in read(latest / 'native/http/checks.json') if r['case'] == 'T-AC11-R']
    assert len(refs) > 0 and all(r['actual'] == r['expected'] and r['passed'] for r in refs)
    data = dict(candidate=current, checker=ref(Path(__file__).resolve()), business_shard=source['cells'],
                reviewed_shard=bounded, distinct_keys=len(per_key), current_specialist_keys=0, keys=per_key,
                prior_index=previous, historical_cases=old, current_scope=measured,
                current_ordinary_R=dict(checked=len(refs), transcript=ref(latest / 'native/http/checks.json'),
                                        native_audit=ref(latest / 'native/http/native.json')),
                equivalence_R=retained, nodes={'W12-B17':'PARTIAL','W12-A11':'PARTIAL','SYS-T-AC11-P':'PARTIAL',
                                               'SYS-T-AC11-N':'PARTIAL','SYS-T-AC11-R':'PASS','SIGN-AC11':'PARTIAL'},
                missing='The registered shard has no same-key specialist native request/outcome for any of the 42 T-AC-11 keys. The historic P/N rows identify a different product. Earlier ordinary R has a current equivalence receipt and new current ordinary R evidence.')
    folder = OUT.parent / 'remediation-025/specialist-inventory'
    folder.mkdir(exist_ok=True, parents=True)
    file = folder / 'comparison.json'
    if file.exists():
        assert read(file) == json.loads(json.dumps(data))
    else:
        with file.open('x', encoding='utf-8') as out:
            json.dump(data, out, ensure_ascii=False, indent=2)
    print(ref(file), len(refs), len(per_key))


if __name__ == '__main__':
    run()
