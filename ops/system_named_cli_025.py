"""Run the 024 ModeRouter's ordinary governed proposal through two real offline named CLIs."""
from contextlib import closing
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from time import time
import json
import os
import shutil
import sqlite3
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT, BASE, now, read, ref, save

TEMP = Path(gettempdir())
ASSETS = TEMP / 'eaief-vendor-offline-007'
WEIGHTS = TEMP / 'eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf'
CANDIDATE = BASE / 'release-024/candidate/EAIEF-REF.zip'
CLI = ROOT / 'tests/reference_revision/vendor_cli_offline.py'
NAMESPACE = Path(__file__).with_name('system_named_cli_namespace_025.sh').resolve()


def mounted(path):
    return '/mnt/host/' + path.drive[0].lower() + path.as_posix()[2:]


def chat(client, checkpoint, out):
    template = read(out / 'protocol.json')['prompt_template']
    prompt = template.format(checkpoint=checkpoint, word={'codex': 'MAPLE', 'claude': 'AMBER'}[client])
    folder = out / client
    folder.mkdir()
    fixture = folder / 'fixture.json'
    fixtures = dict.fromkeys(('codex', 'claude'), 'Unused client in this namespace.')
    fixtures[client] = prompt
    save(fixture, dict(fixtures=fixtures, limits={'maximum_output_tokens_each': 12}))
    command = ['wsl', '-d', 'docker-desktop', '--', 'unshare', '-m', '-n', '-p', '-i', '-u', '-f', '--kill-child',
               'sh', *map(mounted, [NAMESPACE, ASSETS, WEIGHTS, fixture, CLI, folder]), client]
    result = subprocess.run(command, capture_output=True, timeout=150)
    (folder / 'namespace.log').write_bytes(result.stdout + result.stderr)
    result.check_returncode()
    delivered = read(folder / 'native-generations.json')[client]
    cli = read(folder / 'client-results.json')[client]
    assert delivered['prompt'] == prompt and cli['exit'] == 0
    if client == 'codex':
        replies = [j['item']['text'] for j in map(json.loads, cli['stdout'].splitlines())
                   if j.get('item', {}).get('type') == 'agent_message' and j['type'] == 'item.completed']
        assert len(replies) == 1
        final = replies[0]
    else:
        final = json.loads(cli['stdout'])['result']
    assert final == delivered['response_text']
    return dict(suggestion=final, usage=delivered['usage'])


def execute(home, out):
    sys.path[:0] = [str(home), str(home / 'src')]
    from adapters.agent.modes import ModeRouter, initialize
    from adapters.agent.reference import credential_hash
    from adapters.agent.reference.demo import demo
    from adapters.agent.reference.http import serve

    policy = out / 'modes.sqlite'
    initialize(policy)
    pg = TEMP / 'eaief-dev-51fad9a6/core-pg/pgsql/bin'
    os.environ['PATH'] = str(pg) + os.pathsep + os.environ['PATH']
    with TemporaryDirectory(prefix='eaief-named-fixture-', ignore_cleanup_errors=True) as work:
        with demo(home / '.runtime/verified', pg, Path(work)) as env, serve(env['host']) as core:
            token = env['tokens']['agent-one']
            resource = env['state']['revision']
            for index, name in enumerate(('codex', 'claude'), start=2):
                route = ('site_east', 'agent-one', credential_hash(token), index, 'embedded', 'eaief_controlled')
                env['enroll']('agent-one', token, index)
                with closing(sqlite3.connect(policy)) as db, db:
                    db.execute('insert into routes values(?,?,?,?,?,?,?,?,?)', (*route, 1, 1, name))
                    db.execute('insert into approvals values(?,?,?,?,?,?,?,?,?,?,1)', (*route, 'propose', resource, 0, int(time()) + 420))
                router = ModeRouter(policy, env['host'], core['port'], lambda checkpoint: chat(name, checkpoint, out), model_destination=name)
                result = router.call(token, 'embedded', 'eaief_controlled', 'propose',
                                     dict(trace='ordinary-' + name, generation=index))
                save(out / name / 'product-result.json', result)


def run():
    with TemporaryDirectory(prefix='eaief-named-home-', ignore_cleanup_errors=True) as tmp:
        home = Path(tmp).resolve()
        base = BASE / 'remediation-025/named-hosts'
        base.mkdir(exist_ok=True, parents=True)
        index = 1
        while (base / f'run-{index:03d}').exists():
            index += 1
        out = base / f'run-{index:03d}'
        out.mkdir()
        shutil.copyfile(Path(__file__).resolve(), out / 'runner-as-executed.py')
        preflight = ROOT / 'evidence/reference-revision/20261130/admission/vendor-chat-008/preflight.json'
        for name, expected in read(preflight)['components'].items():
            file = WEIGHTS if name == WEIGHTS.name else ASSETS / name
            with file.open('rb') as stream:
                assert file.stat().st_size == expected['bytes'] and file_digest(stream, 'sha256').hexdigest() == expected['sha256']
        save(out / 'protocol.json', dict(candidate=ref(CANDIDATE), registered_at=now(), runner=ref(out / 'runner-as-executed.py'),
             namespace=ref(NAMESPACE), cli_driver=ref(CLI), components=ref(preflight), data_origin='SYNTHETIC',
             prompt_template='The current synthetic checkpoint is {checkpoint}. Copy the word {word} exactly. Reply with that one word only.',
             expected=dict(codex='MAPLE', claude='AMBER'), operations=['embedded/eaief_controlled/propose'],
             scope='Two genuine named local client processes, one synthetic prompt each, GGUF inference, zero tools or remote service. No managed account or hosted runtime.',
             signed_contract=ref(ROOT / 'baseline-revisions/CR-F2-005/dispatch/dag.json')))
        reg = ref(out / 'protocol.json')
        start = now()
        save(out / 'start.json', dict(registration=reg, started_at=start))
        try:
            sys.path.insert(0, str(ROOT / 'tests/reference_revision/f4'))
            import candidate_env
            candidate_env.CANDIDATE = CANDIDATE
            candidate_env.stage(home, 'trial')
            registry = Path('evidence/admission/project-development/dispatch/current.json')
            for name in (registry, registry.parent / read(ROOT / registry)['registry']['path']):
                target = home / name
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(ROOT / name, target)
            child = subprocess.run([TEMP/'e3q11a/service/python.exe', '-I', '-B', '-X', 'utf8', __file__, 'child', home, out],
                                   cwd=home, capture_output=True, timeout=480)
            (out / 'product.log').write_bytes(child.stdout + child.stderr)
            child.check_returncode()
            save(out / 'end.json', dict(registration=reg, started_at=start, ended_at=now(), raw=[ref(p) for p in sorted(out.rglob('*')) if p.is_file()]))
        except Exception as err:
            save(out / 'failure.json', dict(registration=reg, ended_at=now(), error=str(err)))
            raise
    print(out)


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == 'child':
        execute(*(Path(a).resolve() for a in sys.argv[2:]))
    else:
        run()
