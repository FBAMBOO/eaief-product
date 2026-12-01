"""Recalculate ordinary AC02 results directly from the registered source responses and SQLite files."""
import hashlib
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_observed import OUT, checked, connection, read, ref


def verify(folder):
    d = OUT.parent / 'remediation-025/source-acceptance' / folder
    original = d / 'native'
    plan, end = read(d / 'registration.json'), read(d / 'execution.json')
    assert plan['independent_checker'] == ref(Path(__file__).resolve())
    assert end['registration'] == ref(d / 'registration.json') and plan['at'] <= end['end']
    for pointer in (plan['driver'], plan['ordinary_flow'], plan['ordinary_http'], plan['case_registry']):
        checked(pointer)
    result = read(checked(end['native']))
    protocol = read(checked(result['registration']))
    assert plan['candidate'] == result['candidate'] == protocol['candidate'] == read(OUT / 'installed-reference-024.json')['candidate']
    assert plan['at'] <= protocol['registered_at'] <= result['started_at'] <= result['ended_at'] <= end['end']
    for obj in result['raw']:
        checked(obj)
    manifest = read(original / 'http/manifest.json')
    with ZipFile(checked(plan['candidate'])) as archive:
        assert hashlib.sha256(archive.read('adapters/source/metadata_http.py')).hexdigest() == manifest['source']
    assert manifest['producer'] == plan['ordinary_http']['sha256']
    for name, digest in manifest['raw'].items():
        assert ref(original / 'http' / name)['sha256'] == digest
    native = read(original / 'http/native.json')
    raw = {v['test']: v['actual'] for v in read(original / 'http/checks.json') if v['case'] == 'T-AC02-P'}
    for version in ('1.0', '2.0'):
        assert raw['registered adapter handshake ' + version] == [200, version, 'S02', 'metadata_only']
    for error in ('INVALID_SCHEMA', 'VERSION_UNSUPPORTED'):
        assert raw['invalid input contract ' + error] == [422, error]
    assert raw['valid registered schema over HTTP'] == [200, 'valid']
    assert raw['schema version agrees with negotiated version'] == [422, 'VERSION_UNSUPPORTED']
    assert raw['raw bulk operation outside metadata scope'] == [403, {'status': 'unavailable'}]
    assert sorted(native['source_rows']) == [['site_east', 'capacity-plan', 1], ['site_east', 'resource-report', 1], ['site_west', 'west-asset', 1]]
    scoped = [r[1] for r in native['source_rows'] if r[0] == 'site_east']
    assert raw['authorized metadata refs returned by same HTTP-to-source calls'] == [200, 200, scoped, ['site_east']]
    assert raw['reference fields only'] == ['event', 'id', 'revision', 'tenant', 'type']
    assert raw['cache stores typed metadata only'] and native['durable_metadata_cache'] is False
    channels = {}
    for event in native['audit']:
        channels.setdefault(event.get('request'), []).append(event['channel'])
    assert any('source' in flow and 'egress' in flow for request, flow in channels.items() if request)

    runs = read(checked(result['sources']))
    assert {(r['tenant'], r['adapter']) for r in runs} == {('site_east', 'api'), ('site_east', 'sql'), ('site_west', 'file')}
    for run in runs:
        history = run['stages']
        assert [s['stage'] for s in history] == ['create', 'change', 'replayed_watermark', 'tombstone', 'reopen_and_repeat']
        for index, limit in enumerate((2, 4, 4, 5, 5)):
            local = [ev for ev in protocol['ordinary_change_events'][:limit] if ev['tenant'] == run['tenant']]
            last = local[-1]
            state = history[index]
            assert state['snapshot'] == ({} if last['kind'] == 'delete' else {last['id']: last['value']})
            value = json.dumps(last['value']) if last['kind'] != 'delete' else None
            expected = [[last['id'], last['version'], 'deleted' if value is None else 'active', value]]
            assert state['storage'] == dict(cursor=last['cursor'], events=len(local), current=expected)
            if index in (2, 4):
                assert state['storage'] == history[index - 1]['storage'] and state['sync']['events'] == []
        with connection(checked(run['checkpoint'])) as db:
            assert db.execute('pragma integrity_check').fetchone() == ('ok',)
            assert db.execute('select source,tenant,cursor from checkpoints').fetchall() == [(run['adapter'], run['tenant'], last['cursor'])]
            assert db.execute('select id,version,state,value from objects').fetchall() == list(map(tuple, expected))
            assert db.execute('select count(*) from seen_events').fetchone() == (len(local),)

    proposal = read(checked(result['typed']))
    typo = read(checked(end['typo']))
    assert typo['source'] == ref(original / 'registry.sqlite')
    assert typo['output'] == 'INVALID_SCHEMA' and typo['before'] == typo['after']
    corrected = dict(typo['input'])
    corrected['content'] = corrected.pop('contnet')
    assert corrected == proposal['submitted']
    for pointer in (typo['source'], typo['database']):
        with connection(checked(pointer)) as db:
            assert db.execute('pragma integrity_check').fetchone() == ('ok',)
            legacy, = db.execute('select raw from legacy_original').fetchone()
            assert json.loads(legacy) == proposal['input']
            assert db.execute('select count(*) from migration_event').fetchone() == (0,)
            body, = db.execute('select body from information_revision').fetchone()
            typed = json.loads(body)
            assert typed == proposal['typed'] and typed['lifecycle_state'] == 'raw' and typed['trust_assessment']['status'] == 'unverified'
            assert hashlib.sha256(body).hexdigest() == proposal['canonical_sha256']
            assert all(db.execute(f'select count(*) from {t}').fetchone()[0] == n for t, n in typo['before'].items()
                       if t in ('object_head', 'object_revision', 'information_revision', 'legacy_original', 'migration_event'))
    assert proposal['preview']['after']['payload'] == proposal['input']['payload']
    assert proposal['heads_during_preview']['migration_event'] == proposal['heads_after_proposal']['migration_event'] == []
    summary = dict(candidate=plan['candidate'], registered_at=plan['at'], started_at=result['started_at'],
                   ended_at=end['end'], registration=end['registration'], execution=ref(d / 'execution.json'),
                   verifier=ref(Path(__file__).resolve()), nodes={'SYS-T-AC02-P': 'PASS', 'SYS-T-AC02-R': 'PASS',
                   'SYS-T-AC02-N': 'PARTIAL', 'W12-A02': 'PARTIAL', 'SIGN-AC02': 'PARTIAL'},
                   ordinary_observed={'positive_http_checks': len(raw), 'physical_checkpoints': len(runs),
                                     'restart_stages': sum(len(x['stages']) for x in runs), 'legacy_migration_events': 0,
                                     'mistyped_input': typo['output'], 'typed_record_trust': 'unverified'},
                   outstanding='Current-build independent evidence covering every controlled original specialist N condition is absent.',
                   sources=[ref(original / 'http/native.json'), ref(original / 'http/checks.json'), result['sources'],
                            *[s['checkpoint'] for s in runs], result['typed'], end['typo'], typo['source'], typo['database']])
    file = d / 'independent-review.json'
    if file.exists():
        assert read(file) == summary
    else:
        with file.open('x', encoding='utf-8') as out:
            json.dump(summary, out, ensure_ascii=False, indent=2)
    print(summary['nodes'], summary['ordinary_observed'])


if __name__ == '__main__':
    verify(sys.argv[1])
