"""Replay ordinary AC02 source and registry workflows against the pinned 024 distribution."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import secrets
import sqlite3
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import system_source_acceptance as source

DEST = source.BASE / 'remediation-025/source-acceptance'
CANDIDATE = source.BASE / 'release-024/candidate/EAIEF-REF.zip'


def typo(home, out):
    sys.path[:0] = [str(home / 'src'), str(home / 'tests/registry')]
    from eaief.registry import TypeRegistry
    from fixture import session

    source_db = out / 'native/registry.sqlite'
    dbpath = out / 'typo.sqlite'
    shutil.copyfile(source_db, dbpath)
    token = secrets.token_urlsafe(32)
    with closing(sqlite3.connect(dbpath)) as db, db:
        session(db, token, 'SIM', 'SIM:analyst', 'steward')
        assert db.execute("select count(*) from resource_grant where actor='SIM:analyst' and operation='propose_information' and resource='proposed-reading'").fetchone() == (1,)
    port = TypeRegistry(home / '.runtime/verified/F11/contracts', dbpath, token)
    data = source.read(out / 'native/proposal.json')
    assert port.read_information('proposed-reading', 1) == data['typed']
    command = dict(data['submitted'])
    command['contnet'] = command.pop('content')
    with closing(sqlite3.connect(dbpath.as_uri() + '?mode=ro', uri=True)) as db:
        def state():
            return {name: db.execute(f'select count(*) from {name}').fetchone()[0]
                    for name in ('object_revision', 'object_head', 'information_revision', 'legacy_original', 'migration_event')}
        before = state()
        try:
            port.propose('proposed-reading', command)
        except ValueError as err:
            refused = str(err)
        else:
            raise AssertionError('expected a schema error for a mistyped ordinary form field')
        after = state()
    assert refused == 'INVALID_SCHEMA' and before == after
    source.save(out / 'typo.json', dict(input=command, output=refused, before=before, after=after,
                                       source=source.ref(source_db), database=source.ref(dbpath)))


def run():
    source.PKG = CANDIDATE
    assert source.ref(CANDIDATE) == source.read(source.BASE / 'review/installed-reference-024.json')['candidate']
    DEST.mkdir(parents=True, exist_ok=True)
    index = 1
    while True:
        out = DEST / f'run-{index:03d}'
        try:
            out.mkdir()
            break
        except FileExistsError:
            index += 1
    print(out, flush=True)
    source.save(out / 'registration.json', dict(candidate=source.ref(CANDIDATE), at=source.now(),
        driver=source.ref(Path(__file__).resolve()), ordinary_flow=source.ref(Path(source.__file__)),
        ordinary_http=source.ref(source.FROZEN), independent_checker=source.ref(Path(__file__).with_name('verify_system_source_025.py')),
        case_registry=source.ref(source.CASES), data_origin='SYNTHETIC', reference_only='024',
        criteria=dict(P='registered adapter versions, typed tenant-scoped metadata and explicit contract errors',
                      R='tenant-local cursor and version stable across repeat, deletion and process reopen',
                      N='ordinary legal legacy read-only preview and submitted form with content misspelled as contnet; preserve all revisions'),
        excluded='Original specialist N conditions require matching independent specialist evidence.'))
    try:
        source.run(out / 'native')
        sys.path.insert(0, str(source.ROOT / 'tests/reference_revision/f4'))
        import candidate_env
        with TemporaryDirectory(prefix='a02-typo-', ignore_cleanup_errors=True) as temp:
            home = Path(temp).resolve()
            candidate_env.CANDIDATE = CANDIDATE
            candidate_env.stage(home, 'trial')
            fixture = home / 'tests/registry/fixture.py'
            if not fixture.exists():
                fixture.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source.ROOT / 'tests/registry/fixture.py', fixture)
            child = subprocess.run([source.SERVICE, '-I', '-B', '-X', 'utf8', __file__, 'typo', home, out],
                                   cwd=source.ROOT, capture_output=True, timeout=120)
            (out / 'typo.log').write_bytes(child.stdout + child.stderr)
            child.check_returncode()
        source.save(out / 'execution.json', dict(registration=source.ref(out / 'registration.json'),
                    end=source.now(), native=source.ref(out / 'native/execution.json'), typo=source.ref(out / 'typo.json')))
    except Exception as err:
        source.save(out / 'failure.json', dict(ended=source.now(), error=str(err)))
        raise
    return out


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'typo':
        typo(*(Path(arg).resolve() for arg in sys.argv[2:]))
    else:
        run()
