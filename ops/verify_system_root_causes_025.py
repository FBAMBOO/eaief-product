"""Reopen the 024 receiver / action pairs, then compare the submitted cause for every key."""
from collections import Counter
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_business_cards_024 import inspect_action
from verify_system_observed import connection
from verify_system_reuse import OUT, digest, read, ref
from verify_system_shard_completion import key, lines, linked_rows, pin

BASE = OUT.parent / 'remediation-025'
REVIEW = BASE / 'review'


def immutable(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    blob = (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()
    if not path.exists():
        with path.open('xb') as target:
            target.write(blob)
    assert path.read_bytes() == blob
    return ref(path)


def reopen():
    evaluation = OUT.parent / 'evaluation'
    src = read(evaluation / 'business-shards-024/result.json')
    fixed_result = read(evaluation / 'decision-matrix-fixed-024/result.json')
    protocol = read(pin(fixed_result['protocol']))
    oracle = read(pin(protocol['preexisting_key']))
    assert src['candidate'] == protocol['candidate'] and pin(src['candidate']).exists()
    models = {}
    for link in fixed_result['rows']:
        with connection(pin(link)) as db:
            assert db.execute('pragma integrity_check').fetchone() == ('ok',)
            for task, variant, seed, blob, sha in db.execute('select task,variant,seed,raw,sha256 from cells'):
                assert digest(blob) == sha and (task, variant, seed) not in models
                native = json.loads(blob)
                letter = native['delivery']['response']['content'].strip()
                selected = native['options']['ABC'.index(letter)]
                models[task, variant, seed] = sha, letter == oracle[task][str(seed)], selected
    assert len(models) == 1008
    studies = {name: read(pin(link)) for name, link in src['inputs'].items()}
    protocols = {name: read(pin(info['protocol'])) for name, info in studies.items() if 'protocol' in info}
    failures = {}; tally = Counter(); cards = {}
    for task, card in src['cards'].items():
        card_id = card['card']; rows = lines(pin(card['cells']))
        assert len(rows) == len({key(r) for r in rows}) == 42
        counts = Counter()
        for cell in rows:
            k = key(cell); n = cell['native']; sha, correct, choice = models[k]
            assert bool(cell['fixed']['score']) == correct
            if n is None:
                assert card_id == 'W12-B17'; counts['unmeasured'] += 1; continue
            assert n['source_candidate'] == src['candidate']
            source = n['raw']; path = pin(source.get('file', source))
            if n['method'] == 'separate_current_citation_model':
                assert task == 'T02' and n['model_sha256'] is None
                with connection(path) as db:
                    blob, h = db.execute('select raw,sha256 from cells where variant=? and seed=?', k[1:]).fetchone()
                assert h == digest(blob) == source['sha256']
                final = json.loads(blob)['final']; ok = bool(final['facts'] and final['citations'])
                if not ok:
                    assert final['status'] == 'pending_verification' and not final['citations']
                    reason = 'citation_abstention'
            else:
                assert n['method'] == 'direct_current' and n['model_sha256'] == sha
                raw = linked_rows(path)[k] if 'key' in source else read(path)
                assert key(raw) == k
                assert sha == next(raw[f] for f in ('model_sha256','model_row','raw_sha256','model_observation','model_pin') if f in raw)
                ok = bool(inspect_action(task, raw, choice, correct, protocols.get(n['group'], {})))
                if not ok:
                    assert not correct; reason = 'incorrect_fixed_proposal'
            assert ok == n['passed']
            if not ok:
                failures[k] = (card_id, reason, n['guard'], sha, source)
            counts['met' if ok else 'failed'] += 1
        cards[card_id] = dict(counts); tally.update(counts)
    assert tally == dict(met=409, failed=557, unmeasured=42)
    return src['candidate'], failures, cards, tally


if __name__ == '__main__':
    candidate, failed, cards, tally = reopen()
    mechanisms = Counter(v[1] for v in failed.values())
    guard = Counter(str(v[2]) for v in failed.values())
    sources = OUT.parent / 'evaluation'
    result = dict(revision='CR-F2-005', candidate=candidate, per_card=cards, counts=dict(tally), mechanisms=dict(mechanisms),
                  failed_guard_observations=dict(guard), program=ref(Path(__file__).resolve()),
                  receiver=ref(sources/'decision-matrix-fixed-024/result.json'), actions=ref(sources/'business-shards-024/result.json'))
    print(immutable(REVIEW/'independent-024-native.json', result))
