"""Read signed source snapshots, CI artifacts and the isolated release journals independently."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as XML
from zipfile import ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785


ROOT = Path(__file__).resolve().parents[4]
MODEL = 'fct_employee_productivity_daily'
TABLES = {'work_fact', 'time_fact', 'employee_dim'}


def read(path):
    return json.loads(path.read_bytes())


def pin(path):
    return sha256(path.read_bytes()).hexdigest()


def measure(version):
    source = read(ROOT / '.runtime/verified/E3/integration/evidence-report-q11' / version / 'source.json')
    sums = defaultdict(lambda: defaultdict(int))
    for _, employee, day, mode, qty in source['work_fact']:
        if mode == 'production' and '2026-10-01' <= day < '2026-12-01' and int(day[-2:]) <= 20:
            team, = [team for e, team, low, high in source['employee_dim'] if e == employee and low <= day < high]
            sums[team][day[:7]] += qty
    return sums


def target_rows(path, sql):
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        return db.execute(sql).fetchall()


def verify(subject, rerun, out):
    if subject.parent == rerun.parent:
        raise ValueError('Two independently provisioned sets of original artifacts are required')
    observations = []
    def check(case, claim, actual, expected):
        if actual != expected:
            raise ValueError((case, claim, actual, expected))
        observations.append(dict(case=case, claim=claim, actual=actual))

    dag = read(ROOT / '.runtime/verified/plan/dispatch/dag.json')
    card = next(n['detail'] for n in dag['nodes'] if n['id'] == 'W12-A10')
    preconditions = {c['id']: c['preconditions'] for c in card['system_cases']}
    invocations = set()
    with TemporaryDirectory(prefix='eaief-read-ac10-') as temporary:
        git = Path(temporary) / 'reference'
        bundle = ROOT / 'evidence/W08-T02/attempt-003/source-base.bundle'
        subprocess.run(['git', 'clone', '--bare', '--quiet', str(bundle), str(git)], check=True)
        for report in (subject, rerun):
            root = report.parent
            manifest = read(report)
            for name, digest in manifest['raw'].items():
                if pin(root / name) != digest:
                    raise ValueError((report, name))
            check(root.name, 'all observed files accounted for by subject',
                  sorted(manifest['raw']), sorted(p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file() and p != report))
            builds = set()
            for case in preconditions:
                d = root / case
                observed, build = read(d / 'actual.json'), read(d / 'build.json')
                tag = root.name + '/' + case
                head = subprocess.check_output(['git', '-C', git, 'rev-parse', 'HEAD']).decode().strip()
                tree = subprocess.check_output(['git', '-C', git, 'ls-tree', '-r', head])
                check(tag, 'commit from frozen bundle', [observed['commit'], build['base_commit'], (d/'git-head.txt').read_text().splitlines()[0]], [head]*3)
                check(tag, 'Git tree bytes independent', sha256(tree).hexdigest(), pin(d/'git-tree.txt'))
                check(tag, 'TC frozen preconditions', observed['case']['preconditions'], preconditions[case])
                check(tag, 'all original assertions executed', [len(observed['checks']), all(x['passed'] for x in observed['checks'])], [manifest['cases'][case], True])
                ids = set()
                pipeline = read(d / 'pipelines/build.json')
                check(tag, 'all physical inputs and report consumers', sorted(map(tuple, pipeline['edges'])),
                      sorted([(s, MODEL) for s in TABLES] + [(MODEL, 'TeamRows'), ('TeamRows', 'team.rdl'), ('team.rdl', 'EXCELOPENXML')]))
                rdl = XML.parse(d/'reports/team.rdl')
                check(tag, 'native RDL parameter and named input', [[n.get('Name') for n in rdl.findall('.//{*}'+k)] for k in ('ReportParameter','DataSet')], [['Team'],['TeamRows']])
                for version in ('v1', 'v2'):
                    source = measure(version)
                    ci = d / 'observations' / version
                    graph, run = read(ci/'manifest.json'), read(ci/'run_results.json')
                    model_id = 'model.ei_sim.' + MODEL
                    check(tag, version+' exact dbt dependency parents', sorted(graph['nodes'][model_id]['depends_on']['nodes']), sorted('source.ei_sim.approved.'+s for s in TABLES))
                    expected = set(graph['nodes'])
                    actual = {r['unique_id']:r['status'] for r in run['results']}
                    check(tag, version+' exact CI population', len(expected), 9)
                    check(tag, version+' nine independent CI-node results', sorted(actual.items()), sorted((i, 'success' if i == model_id else 'pass') for i in expected))
                    check(tag, version+' dbt invocation binding', graph['metadata']['invocation_id'], run['metadata']['invocation_id'])
                    ids.add(run['metadata']['invocation_id'])
                    invocations.add(run['metadata']['invocation_id'])
                    model_node = graph['nodes'][model_id]
                    for name in TABLES:
                        check(tag, version+' compiled source '+name, '"approved"."'+name+'"' in model_node['compiled_code'], True)
                    source_sql = subprocess.check_output(['git','-C',git,'show',head+':models/'+MODEL+'.sql'])
                    normalize = lambda s: s.replace('\r','').strip()
                    qualified_sql = normalize(source_sql.decode()).replace('))) hours', '))) AS hours')
                    check(tag, version+' registered Git model with signed E3 DuckDB hours alias',
                          normalize(model_node['raw_code']) == qualified_sql and normalize((d/'models'/(MODEL+'.sql')).read_text()) == qualified_sql, True)
                    for team, totals in source.items():
                        key=version+'/'+team
                        with ZipFile(ci/(team+'.xlsx')) as x:
                            sheet = XML.fromstring(x.read('xl/worksheets/sheet1.xml'))
                        rows = [[''.join(c.itertext()) for c in row.findall('{*}c')] for row in sheet.findall('.//{*}row')]
                        expected_rows = [[f'Team {team} | Count {len(totals)} | Total {sum(totals.values())}'], *[[m,str(q)] for m,q in sorted(totals.items())]]
                        check(tag, key+' signed-source keyed quantities vs rendered worksheet', [row for row in rows if row], expected_rows)
                        item = build['outputs'][key]
                        check(tag, key+' retained CI and rendered digests', [item['dbt_manifest'],item['dbt_results'],item['sha256'],item['rdl']], [pin(ci/'manifest.json'),pin(ci/'run_results.json'),pin(ci/(team+'.xlsx')),pin(d/'reports/team.rdl')])
                check(tag, 'separate invocations for two inputs', len(ids), 2)
                target = d / 'release-journal.sqlite'
                active = target_rows(target, 'SELECT tenant,team,id FROM active')
                history = target_rows(target, 'SELECT tenant,team,prior,next,verb,receipt FROM changes')
                images = target_rows(target, 'SELECT id,binding,content FROM image')
                positive = case.endswith('-P')
                check(tag, 'physical target, audit, image counts', [len(active),len(history),len(images)], [int(positive)]*3)
                current_build = sha256(rfc8785.dumps(build)).hexdigest()
                check(tag, 'original CI build identity', current_build, observed['build'])
                builds.add(current_build)
                if positive:
                    tenant,team,prior,image_id,verb,receipt = history[0]
                    check(tag, 'single publication matches target pointer', [tenant,team,prior,image_id,verb], [*active[0][:2],None,active[0][2],'deploy'])
                    record=json.loads(receipt)
                    keys=dict(target_rows(d/'source-policy.sqlite', 'SELECT role,public_key FROM role_key WHERE tenant=\'site_east\''))
                    check(tag, 'two independent public keys', len(set(keys.values())), 2)
                    for role in ('ci','release'):
                        Ed25519PublicKey.from_public_bytes(keys[role]).verify(bytes.fromhex(record[role]), rfc8785.dumps(record['approval']))
                    check(tag, 'two verified signatures on the exact commit-bound build', [record['approval'][k] for k in ('tenant','team','build','plan_sha256','watermark')], ['site_east','A',current_build,observed['plan'],'v1'])
                    ident,binding,content=images[0]
                    check(tag,'physical bytes in released image',[ident,sha256(binding).hexdigest(),sha256(content).hexdigest()], [image_id,image_id,pin(d/'observations/v1/A.xlsx')])
                if case.endswith(('-P','-N')):
                    check(tag,'native dbt errors correspond to physical inputs',[needle in (d/(name+'.log')).read_text(errors='replace') for name,needle in [('bad_grain','grain_mismatch'),('schema_drift','Schema drift')]], [True,True])
                if case.endswith('-N'):
                    check(tag,'actual renderer refused changed contract', [observed['outcomes']['invalid_rdl']['exit_code']!=0,observed['outcomes']['invalid_rdl']['created_workbook'],pin(d/'rdl-failure.log')], [True,False,observed['outcomes']['invalid_rdl']['renderer_log_sha256']])
                if case.endswith('-R'):
                    outcome=observed['outcomes']
                    check(tag,'old approval retained no target after change/recovery', [outcome['before_rdl']!=outcome['after_rdl'],outcome['stale_approval']['outcome'],outcome['resurrected_approval']['outcome']], [True,'refused','refused'])
            check(root.name, 'all three isolated CI builds distinct', len(builds), 3)
    check('both environments','three pairs of CI runs at two watermarks were independently observed',len(invocations),12)
    notes = "The formal AC fixes the rights of the real enterprise without SIT, data and distribution targets, the standard answers approved by the responsible person, and the corresponding independent acceptances."
    review=dict(node_id='W12-A10',producer_id='Codex /root/platform',reviewer_id='Codex /root/baselines',status='INCONCLUSIVE',reason=notes,
                reviewed_at=datetime.now(timezone.utc).isoformat(),subject_path=subject.relative_to(ROOT).as_posix(),
                subject_sha256=pin(subject),replay_sha256=pin(rerun),checks=observations,count=len(observations))
    out.write_text(json.dumps(review,ensure_ascii=False,indent=2)+'\n','utf8')
    print(len(observations),pin(out))


if __name__=='__main__':
    verify(*(Path(arg).resolve() for arg in sys.argv[1:]))
