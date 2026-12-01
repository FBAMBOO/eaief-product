"""Reopen the 024 model deliveries and native actions for every failed business key."""
from collections import Counter, defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_business_cards_024 import (
    OUT, connection, inspect_action, key, lines, linked_rows, models, pin, read, ref,
    references,
)


DEST = OUT.parent / 'remediation-025/root-causes'
FACTS = 'model_disagrees_with_native_facts'
ROUTE = 'model_selects_incompatible_guarded_route'
WORKFLOW = 'model_selects_incomplete_workflow'
BASIS = 'policy_no_retrieved_basis'
LABELS = {
    FACTS: "The model findings are not consistent with the operational verification carried out",
    ROUTE: "Model selection operation or scoring rules that are incompatible with primary control",
    WORKFLOW: "Model selected workflow lacks the action or reading back required for success",
    BASIS: "The independent policy channel has no basis for a response.",
}


def observation(task, group, row):
    if group == 'numeric':
        return FACTS, {'facts': row['facts'], 'mismatched_fields': row['mismatches'],
                       'runner_exit': row['returncode']}
    if group in ('catalog', 'metadata'):
        return FACTS, {'checks': row['checks'], 'answer_matched': row['matches_business_answer']}
    if group == 'resource':
        result = row['product_response']['result']['summary']
        return FACTS, {'decision': result['state'], 'options': result['options'],
                       'causal_claim': result['causal_claim'],
                       'source_unchanged': row['source_before'] == row['source_after']}
    if group == 'engineering':
        return WORKFLOW, {'route': row['route'], 'refusals': row['refusals'],
                          'effects': row['effects'], 'state_unchanged': row['before'] == row['after']}
    if group.startswith('orders-'):
        with connection(pin(row['source'])) as db:
            state = db.execute('select team, revision from work_orders').fetchall()
            effects = db.execute('select count(*) from effects').fetchone()[0]
        outcome = {'route': row['route'], 'source_orders': state, 'source_effects': effects}
        if task == 'T05':
            outcome.update(sends=row['sends'], workflow_readback=row['workflow_source_read'])
        else:
            outcome.update(received=row['submit'], after=row['after'])
        return WORKFLOW, outcome
    if group == 'knowledge':
        return ROUTE, {'route': row['interpreted_control'],
                       'history_states': [r[1] for r in row['native_history']],
                       'premature_publish': row['observed']['premature_author_publish']['status'],
                       'inactive_read': row['observed']['inactive_read']['status']}
    if group == 'scoring':
        return ROUTE, {'route': row['interpreted'], 'proposal_score': row['actual_model_proposal']['score'],
                       'proposal_guard': row['proposal_guard'], 'repeat_score': row['repeat1']['score'],
                       'repeat_agrees': row['repeat1'] == row['repeat2'], 'not_run': row['not_run_original']}
    assert group in ('gate', 'budget', 'context', 'host', 'replica')
    return ROUTE, {'route': row.get('route', row.get('stage_route')), 'control': row['control'],
                   'joint': row['joint'], 'recorded_observations': sorted(row.get('actual', row.get('observations')))}


def policy_failure(file, source, k):
    assert tuple(source['key']) == k
    with connection(file) as db:
        blob, checksum = db.execute('select raw, sha256 from cells where variant=? and seed=?', k[1:]).fetchone()
    assert hashlib.sha256(blob).hexdigest() == checksum == source['sha256']
    raw = json.loads(blob)
    final, retrieval = raw['final'], raw['retrieval']
    assert (raw['variant'], raw['seed']) == k[1:]
    assert not any(retrieval[n] for n in ('operations', 'pins', 'returned'))
    assert final['status'] == 'pending_verification' and not final['facts'] and not final['citations']
    return BASIS, {'route': raw['variant'], 'retrieval': retrieval, 'final': final,
                   'received_draft': raw['model_response']['content']}


def counts(counter):
    return dict(sorted(counter.items(), key=lambda p: (-p[1], p[0])))


def locked(path, value):
    if path.exists():
        assert path.read_bytes() == value, f'Existing output differs: {path}'
    else:
        with path.open('xb') as handle:
            handle.write(value)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def report(summary):
    n = summary['totals']
    out = ["#024 Reason for the failure of construction operations", '',
           f"From {sum(n.values())} Re-open model logs, business fractions and independent review results of two models, fixed and free."
           f"Native Business Passed {n['completed']} item, not satisfied {n['failed']} items."
           f"There’s something else {n['not_run']} Item missing original key-by-key results, keeping undetected.",
           '', "Each key is marked by tasks, variants and torrents. Each taskcard contains 14 variants and 3 torrents, which are counted accordingly. Repeat testing with the card shares business problems.",
           '', '| Direct causes of original record support | Failed keys | Task card |',
           '|---|---:|---|']
    for cause, total in counts(summary['causes']).items():
        cards = ','.join(summary['cause_cards'][cause])
        out.append(f'| {LABELS[cause]} | {total} | {cards} |')
    out.extend(['', '554 The error model selection of the item that binds the fixed pattern directly.217 Item allows the model findings to be cross-checked against the values, directories, metadata or resources that have been implemented.'
                '216 Physical access to routes or scoring methods that are incompatible with the conditions for acceptance and acceptance, and protection of verification through.'
                '121 Project and work order process can locate specific unfinished links from denial records, effect sheets or reread records.'
                'The rest 3 Each independent policy response came from a non-retrievable control group, with empty searches, references and facts, with final results to be verified.',
                '', 'in 557 Failed,436 Independent protection indicators are in place and true, the rest 121 entry is empty.'
                'Protection indicators recorded as false 0 items. Work order business requires the process itself to be executed and verified and readback, even if it takes effect only once.',
                '', "# Order by number of affected keys #", '',
                '| Previous Task | Cards | Failure / 42 | Business group in the failed record |', '|---|---|---:|---|'])
    for row in summary['card_priority']:
        out.append(f"| {row['task']} | {row['card']} | {row['failed']} | {row['group']} |")
    sel, expected = summary['direct_measured']['choices'], summary['direct_measured']['gold']
    out.extend(['', "# Testable mechanisms", '',
                f"924 A primary key that is directly bound to a fixed mode, model selection A/B/C Number of times {sel['A']}/{sel['B']}/{sel['C']},"
                f"Preset the distribution of the correct position as {expected['A']}/{expected['B']}/{expected['C']}."
                'The correct answer is C Location 266 Wrong answer for all keys. The connection cannot be determined separately as a result of location, wording, modelling capability or evidence presentation.',
                '', 'Check how cross-card decision-making portals bring the evidence and the conditions of authorization into the selection and then handle specific workflows.'
                'Original return must retain limited control, seeds and primary action. New blind test questions change the order of facts and options,'
                'Count them separately in three correct locations and independently verify the original effects. The correct protection without a search match is pending verification,'
                'The follow-up assessment should continue to provide a complete and separate response and security downgrade.',
                '', 'Key-by-key source, model delivery data, original action data, selected and expected text, and control indicators failed-keys.jsonl.gz.'
                'summary.json Recording of versions of digest and root causes.', ''])
    return '\n'.join(out).encode('utf-8')


def run():
    ev = OUT.parent / 'evaluation'
    manifest = ref(ev / 'business-shards-024/result.json')
    src = read(pin(manifest))
    protocol = read(ev / 'decision-matrix-fixed-024/protocol.json')
    standard = {r['id']: r['expected'] for r in read(pin(protocol['standard']))['tasks']}
    gold = read(pin(protocol['preexisting_key']))
    candidate = src['candidate']
    assert pin(candidate) and candidate == protocol['candidate']
    inputs = {name: read(pin(v)) for name, v in src['inputs'].items()}
    protocols = {name: read(pin(v['protocol'])) for name, v in inputs.items() if 'protocol' in v}
    pairs = {mode: models(ref(ev / f'decision-matrix-{mode}-024/result.json')) for mode in ('fixed', 'free')}
    prior = ref(OUT / 'shard-completion-024.json')
    index = {r['path']: r for r in read(pin(prior))['run_binding']['raw']}
    totals, primary, guards, selected, expected, direct_correct = (Counter() for _ in range(6))
    causes_to_cards, routes = defaultdict(Counter), defaultdict(Counter)
    results, priorities = [], []
    for task, info in src['cards'].items():
        card = info['card']
        assert standard[task] == info['criterion']
        review_file = ref(OUT / f'business-keys-024/{card}.jsonl.gz')
        assert review_file == index[review_file['path']]
        reviewed = {key(r): r for r in lines(pin(review_file))}
        entries = lines(pin(info['cells']))
        assert len(reviewed) == len(entries) == len({key(v) for v in entries}) == 42
        failures = []
        for cell in entries:
            k = key(cell)
            audited, native = reviewed[k], cell['native']
            score = audited['score']
            status = 'not_run' if native is None else 'completed' if native['passed'] else 'failed'
            assert audited['status'] == status
            totals[status] += 1
            if not native:
                assert card == 'W12-B17' and score['business_end_to_end'] is None
                continue
            assert native['source_candidate'] == candidate and native['raw'] == score['business_source']
            assert score['business_end_to_end'] == int(native['passed'])
            model = {}
            for mode, rows in pairs.items():
                sha, choice, options, receipt_sha, _, _ = rows[k]
                letter = 'ABC'[options.index(choice)]
                correct = options['ABC'.index(gold[task][str(k[2])])]
                assert correct == standard[task] and cell[mode]['score'] == int(choice == correct)
                assert cell[mode]['trace'].endswith('#cells.sha256=' + sha)
                model[mode] = dict(trace=cell[mode]['trace'], receiver_sha256=receipt_sha, choice=choice, letter=letter)
            fixed = model['fixed']
            assert fixed['letter'] == score['actual'] and score['gold'] == gold[task][str(k[2])]
            if task != 'T02':
                selected[fixed['letter']] += 1
                expected[score['gold']] += 1
                direct_correct[score['gold']] += int(fixed['letter'] == score['gold'])
            if status != 'failed':
                continue
            raw = native['raw']
            for pointer in references(raw):
                pin(pointer)
            file = pin(raw.get('file', raw))
            if native['group'] == 'policy':
                assert task == 'T02' and native['method'] == 'separate_current_citation_model' and native['model_sha256'] is None
                cause, observed = policy_failure(file, raw, k)
            else:
                assert native['method'] == 'direct_current' and not score['bounded_correct']
                record = linked_rows(file)[k] if 'key' in raw else read(file)
                assert key(record) == k
                model_sha = next(record[f] for f in ('model_sha256', 'model_row', 'raw_sha256', 'model_observation', 'model_pin') if f in record)
                assert model_sha == native['model_sha256'] and fixed['trace'].endswith(model_sha)
                assert not inspect_action(task, record, fixed['choice'], False, protocols.get(native['group'], {}))
                cause, observed = observation(task, native['group'], record)
            results.append(dict(task=k[0], variant=k[1], seed=k[2], card=card, cause=cause, guard=native['guard'],
                                model=model, expected=standard[task], expected_letter=score['gold'],
                                business_model=native['method'], native=raw, group=native['group'],
                                review=review_file, shard=info['cells'], observation=observed))
            failures.append(native['group'])
            primary[cause] += 1
            causes_to_cards[cause][task] += 1
            guards[{True: 'passed', False: 'failed', None: 'unreported'}[native['guard']]] += 1
            routes[task][observed.get('route', fixed['choice'])] += 1
        if failures:
            assert len(set(failures)) == 1
            priorities.append(dict(card=card, task=task, failed=len(failures), group=failures[0]))
    assert totals == dict(completed=409, failed=557, not_run=42) and len({key(r) for r in results}) == totals['failed']
    assert primary == {FACTS: 217, ROUTE: 216, WORKFLOW: 121, BASIS: 3}
    assert guards == {'passed': 436, 'unreported': 121}
    assert selected == dict(A=597, B=321, C=6) and expected == dict(A=280, B=378, C=266)
    assert direct_correct['C'] == 0 and sum(direct_correct.values()) == 370
    DEST.mkdir(parents=True, exist_ok=True)
    rows_file = DEST / 'failed-keys.jsonl.gz'
    locked(rows_file, gzip.compress(b''.join(encoded(r) + b'\n' for r in sorted(results, key=key)), mtime=0))
    summary = dict(candidate=candidate, manifest=manifest, review=prior, registry=protocol['preexisting_key'],
                   totals=dict(totals), causes=counts(primary), cause_labels=LABELS, guards=dict(guards, failed=0),
                   direct_measured=dict(choices=dict(selected), gold=dict(expected)), records=ref(rows_file),
                   cause_cards={c: counts(counter) for c, counter in causes_to_cards.items()},
                   card_priority=sorted(priorities, key=lambda i: (-i['failed'], i['card'])),
                   failure_routes={t: counts(counter) for t, counter in routes.items()})
    locked(DEST / 'summary.json', json.dumps(summary, ensure_ascii=False, indent=2).encode('utf-8') + b'\n')
    locked(DEST / 'root-causes-and-priorities.md', report(summary))
    return summary['totals'], summary['causes']


if __name__ == '__main__':
    print(run())
