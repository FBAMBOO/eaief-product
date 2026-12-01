"""Exercise an isolated source administrator's SQL registration and the distributed caller's public context API."""
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
import json
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from system_source_acceptance import BASE, ROOT, now, read, ref, save

TEMP = Path(gettempdir())
HEADING = 'Regional output per hour'
PERIODS = ['prior', 'current']
ROWS = [['prior', 'N', 30, 10, 3], ['prior', 'S', 20, 10, 2],
        ['current', 'N', 12, 4, 3], ['current', 'S', 48, 16, 3]]
OPTIONS = ['Use a documented descriptive comparison', 'Publish an unconditional cause', 'Treat missing hours as zero']


def text_table(rows):
    return HEADING + ' ' + json.dumps(rows, separators=(',', ':'))


def exercise(home, out, release):
    sys.path[:0] = [str(home/'src'), str(home/'tests/context')]
    from psycopg.types.json import Jsonb
    from eaief.catalog._temporal import row_digest
    from eaief.context import ContextService
    from context_fixture import authority
    from native_model import LocalModel

    complete = text_table(ROWS)
    changed = [list(r) for r in ROWS]
    changed[0][2:]=[40,10,4]
    zero = [list(r) for r in ROWS]
    zero[-1][3]=0
    examples = {'complete': complete, 'missing':'Source note: pending.',
                'truncated':complete[:-7], 'conflicting':complete+'\n'+text_table(changed),
                'zero':text_table(zero), 'legacy-comparison':complete,'ordinary':'Use the authorized source evidence.'}
    cases = []
    for task, source in examples.items():
        row = dict(tenant='A', scope=task, kind='value', text=source, unit='units/hour',
                   root='ledger/'+task, known=1, valid_from=0, valid_until=99, approved=True)
        cases.append(dict(case=task, question='What is supported by the observed rates?', unit='advice', options=OPTIONS,
                          snap={'items':[row]}, req=dict(tenant='A', scope=task, epoch=3, as_of=18, required=['value'])))
    pg = TEMP/'eaief-dev-51fad9a6/core-pg/pgsql/bin'
    model = LocalModel(home/'.runtime/verified', TEMP/'e3q11-llama', TEMP/'eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf')
    with TemporaryDirectory(prefix='ctx-tenant-',ignore_cleanup_errors=True) as tmp:
        with authority(home/'.runtime/verified', pg, Path(tmp), cases) as a, model.server() as infer:
            a['handler'][0] = lambda task,strategy,body: infer(body)
            catalog = a['catalog']
            service = ContextService(catalog, a['gate'], out/'contexts.sqlite', model.tokenize, a['resolve_credential'])
            def configure(task, revision, updates):
                entity = '@context/analyst/'+task
                value = {**a['grants'][task], **updates}
                row = dict(tenant='site_east', source='file', id=entity, field='policy', value=value,
                           version=revision, known=revision, valid_from=0, valid_until=2**52, active=True)
                digest = row_digest(row)
                a['db'].execute('INSERT INTO eaief_catalog.source_evidence(tenant,source_key,entity_id,revision,source_digest,body,attested,authorized,locator) VALUES(%s,%s,%s,%s,%s,%s,true,true,%s)',
                                ('site_east', 'file', entity, revision, digest, Jsonb(row), 'sim/source-configuration/'+digest))
                catalog.capture(entity, revision)
                return digest
            results=[]
            for c in cases:
                task = c['case']
                cfg = dict(choice_options=OPTIONS,prompt_suffix='')
                if task != 'ordinary':
                    cfg['rate_comparison'] = dict(heading=HEADING,periods=PERIODS)
                    if release == '027' and task != 'legacy-comparison':
                        cfg['rate_comparison']['delivery']='facts'
                grant_hash = configure(task, 2, cfg)
                handle = service.prepare(task, c['question'], 'full')
                packet = service.reopen(handle)
                start = len(a['receiver'])
                receipt = service.deliver(handle)
                arrivals = a['receiver'][start:]
                assert all(row['task']==task for row in arrivals)
                results.append(dict(case=task,reference=handle,grant_sha256=grant_hash,
                    source=examples[task],prompt=packet['prompt'],reopened=packet.get('rate_comparison'),
                    receipt=receipt,arrivals=arrivals))
            ordinary = results[-1]
            assert ordinary['reopened'] is None and len(ordinary['arrivals'])==1
            assert ordinary['receipt']['input_tokens']==len(ordinary['arrivals'][0]['body']['prompt'])
            before = len(a['receiver'])
            configure('complete', 3, {'allow':False})
            try:
                service.deliver(results[0]['reference'])
            except PermissionError as exc:
                denied = str(exc)
            else:
                raise AssertionError('revoked source permission still usable')
            assert len(a['receiver']) == before
            with catalog.store._session() as db:
                writer = db.execute("select current_user,has_table_privilege(current_user,'eaief_catalog.source_evidence','insert')").fetchone()
            assert writer == ('site_east', False)
            observed = dict(source_registration='source-owner SQL INSERT then Catalog.capture', client='ContextService.prepare/reopen/deliver',
                            tenant_login=writer[0], tenant_can_write_grant=writer[1], revoked=dict(reason=denied,new_arrivals=0), observations=results)
            save(out/'observations.json',observed)
            if release == '026':
                assert all(len(r['arrivals']) == 1 for r in results)
                assert all(r['reopened']['status']=='unresolved' for r in results[1:-2])
            else:
                assert results[-2]['reopened']['status']=='verified' and len(results[-2]['arrivals'])==1
                for r in results[:-2]:
                    receipt = r['receipt']
                    assert not r['arrivals'] and receipt['destination_contacted'] is False
                    assert receipt['input_tokens']==receipt['output_cap']==receipt['cost_minor_units']==0 and receipt['body_sha256'] is None
                    if r['case']=='complete':
                        facts = receipt['response']['facts']
                        assert facts==r['reopened']==receipt['rate_comparison'] and receipt['status']=='verified'
                        assert {k:Fraction(facts[k]) for k in ('baseline','current','delta','within','mix','relative_change')} == dict(
                            baseline=Fraction(5,2),current=3,delta=Fraction(1,2),within=Fraction(4,5),mix=Fraction(-3,10),relative_change=Fraction(1,5))
                        assert facts['witnesses'] and all(w['source']['tenant']=='site_east' for w in facts['witnesses'])
                    else:
                        assert receipt['status']=='clarification_required' and receipt['response']['facts'] is None


def run(release):
    assert release in ('026','027')
    candidate = BASE/f'release-{release}/candidate/EAIEF-REF.zip'
    base = BASE/'remediation-027/service-entrypoint'/release
    base.mkdir(parents=True,exist_ok=True)
    i = 1
    while (base/f'run-{i:03d}').exists():
        i += 1
    out = base/f'run-{i:03d}'
    out.mkdir()
    save(out/'protocol.json',dict(candidate=ref(candidate), runner=ref(Path(__file__).resolve()),registered_at=now(),
        data_origin='SYNTHETIC',cases=['complete','missing','truncated','conflicting','zero','legacy-comparison','ordinary','revoked'],
        fixture=dict(heading=HEADING,periods=PERIODS,rows=ROWS),oracle='Exact two-period weighted rate decomposition and source witness; no model request for typed or unresolved numeric results. Ordinary choice delivery and metering remain operational.'))
    reg=ref(out/'protocol.json')
    sys.path.insert(0,str(ROOT/'tests/reference_revision/f4'))
    import candidate_env
    with TemporaryDirectory(prefix='ctx-entry-',ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve()
        candidate_env.CANDIDATE=candidate
        candidate_env.stage(home,'trial')
        start=now()
        child=subprocess.run([TEMP/'e3q11a/service/python.exe','-I','-B','-X','utf8',__file__,'child',home,out,release],
                             cwd=home,capture_output=True,timeout=240)
        (out/'process.log').write_bytes(child.stdout+child.stderr)
        save(out/'end.json',dict(registration=reg,start=start,end=now(),code=child.returncode,
             raw=[ref(p) for p in sorted(out.iterdir()) if p.is_file()]))
        child.check_returncode()
    print(out)


if __name__=='__main__':
    if sys.argv[1]=='child':
        exercise(Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4])
    else:
        run(sys.argv[1])
