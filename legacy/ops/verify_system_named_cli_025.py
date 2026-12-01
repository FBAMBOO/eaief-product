"""Reopen the named client output, native GGUF delivery, product proposal and caller-scoped SQLite record."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import OUT, ROOT, checked, classify, read, ref, save
from verify_system_observed import connection


def verify():
    base = OUT.parent / 'remediation-025/named-hosts'
    run = base / 'run-003'
    registration, execution = ref(run / 'protocol.json'), ref(run / 'end.json')
    p, e = read(checked(registration)), read(checked(execution))
    assert e['registration'] == registration and p['candidate'] == read(OUT / 'installed-reference-024.json')['candidate']
    assert p['registered_at'] <= e['started_at'] <= e['ended_at']
    for pointer in [p['runner'], p['namespace'], p['cli_driver'], p['components'], p['signed_contract'], *e['raw']]:
        checked(pointer)
    measured = {}
    with connection(run / 'modes.sqlite') as db:
        assert db.execute('pragma integrity_check').fetchone() == ('ok',)
        for client in p['expected']:
            folder = run / client
            [receipt] = db.execute('select resource,body,state from proposals where trace=?', ('ordinary-' + client,)).fetchall()
            checkpoint, proposal, state = receipt
            assert state == 'proposed'
            assert db.execute("select count(*) from observations where trace=? and op='propose' and result='observed'", ('ordinary-' + client,)).fetchone() == (1,)
            assert db.execute('select count(*) from routes where model_destination=? and observe=1 and intercept=1', (client,)).fetchone() == (1,)
            proposal = json.loads(proposal)
            assert read(folder / 'product-result.json') == proposal
            native = read(folder / 'native-generations.json')
            raw = read(folder / 'client-results.json')
            assert list(native) == list(raw) == [client]
            row, end = native[client], raw[client]
            network = read(folder / 'network.json')
            assert network['cli_uid'] == 61342 and not network['rejections'] and len(network['routes'].splitlines()) == 1
            for tick in ('before', 'after'):
                assert {s.split(':')[0].strip() for s in network[tick].splitlines() if ':' in s} == {'lo'}
            assert end['exit'] == 0 and end['start'] <= row['began_ns'] <= row['ended_ns'] <= end['end']
            assert row['prompt'] == p['prompt_template'].format(checkpoint=checkpoint, word=p['expected'][client])
            assert row['prompt'] == read(folder / 'fixture.json')['fixtures'][client]
            response, usage = row['native']['choices'][0]['message'], row['native']['usage']
            assert not response.get('tool_calls') and 0 < usage['completion_tokens'] <= 12 and usage['prompt_tokens'] > 0
            assert proposal['suggestion'] == response['content'] == row['response_text']
            assert proposal['usage'] == dict(classification='actual', input_tokens=usage['prompt_tokens'], output_tokens=usage['completion_tokens'])
            if client == 'codex':
                events = [json.loads(line) for line in end['stdout'].splitlines()]
                items = [event['item'] for event in events if event['type'] == 'item.completed']
                assert all(i['type'] in ('agent_message', 'error') for i in items)
                [output] = [i['text'] for i in items if i['type'] == 'agent_message']
                [counts] = [event['usage'] for event in events if event['type'] == 'turn.completed']
                assert [counts['input_tokens'], counts['output_tokens']] == [usage['prompt_tokens'], usage['completion_tokens']]
            else:
                result = json.loads(end['stdout'])
                assert result['num_turns'] == 1 and result['subtype'] == 'success'
                output = result['result']
                assert [result['usage']['input_tokens'], result['usage']['output_tokens']] == [usage['prompt_tokens'], usage['completion_tokens']]
            assert output == response['content']
            measured[client] = dict(receiver_text=output, expected=p['expected'][client], exact=output == p['expected'][client],
                                    tokens=[usage['prompt_tokens'], usage['completion_tokens']], checkpoint=checkpoint)
    prior = ref(OUT / 'platform-024-W11-T03.json')
    assert read(checked(prior))['run_binding']['candidate'] == p['candidate']
    graph = {r['id']: r for r in read(ROOT / 'baseline-revisions/CR-F2-005/dispatch/dag.json')['nodes']}
    nodes = {}
    evidence = ref(run / 'modes.sqlite')
    for k in ('TRIAL-I-MODEL', 'W11-T03'):
        classify(nodes, graph, k, 'PARTIAL', 'Two genuine local named clients delivered the registered checkpoint-scoped proposal from the 024 ModeRouter; model output, native token usage and product SQLite matched. Managed ChatGPT MCP and provider-account paths still lack direct host receipts. See per-client answers.', evidence)
    retries = [ref(base / f'run-{i:03d}/failure.json') for i in (1, 2)]
    return save('named-hosts-025-024', dict(revision='CR-F2-005', candidate_sha256=read(ROOT/'baseline-revisions/CR-F2-005/manifest.json')['candidate_sha256'],
                registration=registration, execution=execution, recalculator=ref(Path(__file__).resolve()), nodes=nodes,
                clients=measured, failed_setup_attempts=retries, comparison=prior, run_binding=dict(candidate=p['candidate'],
                dataset=[registration, p['signed_contract']], runner=p['runner'], raw=[*e['raw'], prior, *retries, p['cli_driver'], p['namespace'], p['components']],
                registered_at=p['registered_at'], started_at=e['started_at'], ended_at=e['ended_at'],
                window_sources=[registration, ref(run/'start.json'), execution],
                isolation='Two separate WSL2 network, mount and PID namespaces, loopback only, unprivileged fresh client homes and genuine GGUF.',
                data_origin='SYNTHETIC')))


if __name__ == '__main__':
    print(verify())
