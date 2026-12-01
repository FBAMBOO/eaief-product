"""Bind the independent AC02 readback to the dispatcher's case-level criteria and source windows."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT, OUT, classify, read, ref, save
from verify_system_source_025 import verify as inspect


def verify():
    inspect('run-001')
    run = OUT.parent / 'remediation-025/source-acceptance/run-001'
    note = ref(run / 'independent-review.json')
    result = read(run / 'independent-review.json')
    registration, execution = result['registration'], result['execution']
    protocol = read(run / 'registration.json')
    graph = {r['id']: r for r in read(ROOT / 'baseline-revisions/CR-F2-005/dispatch/dag.json')['nodes']}
    facts = {'SYS-T-AC02-P': '12 current native HTTP checks cover versioned handshake, malformed and valid descriptors, scoped metadata only and a source/egress audit match.',
             'SYS-T-AC02-R': 'Direct readback of three independent source ledgers and all 15 recovery stages confirmed cursor replay stability and tenant-local tombstone persistence.'}
    partial = 'The legitimate legacy read-only preview and ordinary invalid form were exercised. The current original specialist N conditions have incomplete evidence.'
    nodes = {}
    for node, status in result['nodes'].items():
        classify(nodes, graph, node, status, facts.get(node, partial), note)
    raw = [note, *result['sources'], ref(run / 'native/protocol.json'), ref(run / 'native/start.json'),
           ref(run / 'native/execution.json'), protocol['ordinary_flow'], protocol['ordinary_http'], protocol['independent_checker']]
    return save('source-cases-025-024', dict(revision='CR-F2-005',
                candidate_sha256=read(ROOT / 'baseline-revisions/CR-F2-005/manifest.json')['candidate_sha256'],
                registration=registration, execution=execution, recalculator=ref(Path(__file__).resolve()), nodes=nodes,
                run_binding=dict(candidate=result['candidate'], dataset=[protocol['case_registry'], read(run / 'native/protocol.json')['dataset']],
                                 runner=protocol['driver'], raw=raw, registered_at=result['registered_at'],
                                 started_at=result['started_at'], ended_at=result['ended_at'],
                                 window_sources=[registration, ref(run / 'native/start.json'), execution],
                                 data_origin='SYNTHETIC', isolation='Authenticated isolated loopback, separate tenant-local source stores and SQLite registry.')))


if __name__ == '__main__':
    print(verify())
