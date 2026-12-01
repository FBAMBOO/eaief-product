"""Scope previous native receipts to specific unmodified operations across every build, including rejected builds."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_installed import ROOT,OUT,read,ref,checked,inventory,save
from verify_system_equivalence_021 import pins
from verify_system_reuse import canonical

# Only direct native studies here. Studies that prepared M05 context through
# the shared planning fixture, started the changed UI, or ran the model stay out.
PREFIX={
 'knowledge':('src/eaief/knowledge/','src/eaief/validation/','src/eaief/registry/','src/eaief/storage/','tests/knowledge/','tests/validation/'),
 'source':('adapters/source/','src/eaief/catalog/','src/eaief/registry/','src/eaief/storage/','tests/catalog/','tests/sources/','tests/registry/','tests/storage/'),
 'relations':('src/eaief/relations/','src/eaief/catalog/','src/eaief/registry/','src/eaief/storage/','tests/catalog/','tests/registry/','tests/storage/','adapters/source/'),
 'scoring':('src/eaief/observability/',),
 'workflow':('src/eaief/workflow/','src/eaief/audit/','src/eaief/budget/','src/eaief/execution/','src/eaief/reconciliation/','src/eaief/policy/','src/eaief/approval/','src/eaief/storage/','tests/workflow/','tests/execution/','tests/agent/workflow_fixture.py','tests/budget/'),
}
STUDIES={
 'knowledge-cases-018':('knowledge','Original native knowledge revision and release state, role checks, read and retention restore.'),
 'finding-F07-018':('knowledge','Seven native revisions and cold restoration of withdrawn knowledge.'),
 'source-case-016-r2':('source','Native source metadata adapters, persistence, version and checkpoints.'),
 'knowledge-cases-016-r2':('knowledge','The previously accepted native restore and purpose boundary only.'),
 'affected-relations-020':('relations','Only original relation aggregation/version and out-of-order persisted-source timing. The M05 withdrawal subcase is separately exercised on 024.'),
 'scoring-risk-021':('scoring','The original 34 direct M15 scoring observations with individual prohibited counters and separately constructed 16-cell complete fixture.'),
 'workflow-impact-021':('workflow','Native short-task, durable budget and action reconciliation runs using the existing PostgreSQL and SQLite interfaces.'),
}

def verify():
    selected=ref(OUT/'installed-reference-024.json')
    inst=read(checked(selected))
    order=['016','018','019','020','021','022','023','024']
    packages={}
    scans={}
    for build in order:
        if build in ('022','023'):
            cand=read(OUT/('rejected-installation-'+build+'.json'))['candidate']
        else:
            cand=read(OUT/('installed-reference'+('' if build=='016' else '-'+build)+'.json'))['candidate']
        packages[build]=cand
        scans[build]=inventory(cand)[0]
    assert inst['parent']==packages['021'] and inst['build_parent']==packages['023']
    assert [v['candidate'] for v in inst['intermediate_builds']]==[packages['022'],packages['023']]
    prior=read(OUT/'equivalence-021.json')
    original16=read(OUT/'equivalence-018.json')
    graph={n['id']:n for n in read(ROOT/'baseline-revisions/CR-F2-005/dispatch/dag.json')['nodes']}
    nodes={};plans={};external={}
    for name,(group,operation) in STUDIES.items():
        link=ref(OUT/(name+'.json'))
        old=read(checked(link))
        binding=old['run_binding']
        release=next(build for build,candidate in packages.items() if candidate==binding['candidate'])
        chain=order[order.index(release):]
        # Named member families include private helpers, native schema and fixture blobs.
        prefix=PREFIX[group]
        components={k:h for k,h in scans[release].items() if k.startswith(prefix)}
        assert components and all({k:v for k,v in scans[num].items() if k.startswith(prefix)}==components for num in chain)
        plan=old['registration'];plans[plan['path']]=plan
        for f in [old['recalculator'],binding['runner'],binding['dataset'],*pins(read(checked(plan)))]:
            if f['path'].startswith(('ops/','tests/','adapters/','baseline-revisions/','.runtime/verified/')):
                checked(f);external[f['path']]=f['sha256']
        for node,out in old['nodes'].items():
            if name=='affected-relations-020' and not (node.endswith('03') or 'AC03-' in node or node=='W12-F12'):continue
            if release in ('016','018','020') and (node not in prior['nodes'] or prior['nodes'][node]['review']!=link):continue
            if release=='016':
                components=original16['nodes'][node]['components']
                assert all(all(scans[num].get(k)==v for k,v in components.items()) for num in chain)
            status=out['status']
            record=dict(review=link,source_candidate=packages[release],status=status,components=components,finding=operation+' Each listed component is identical at all intervening builds, including the rejected installations. Original study version, eligibility and window retained.')
            if status=='PASS':
                assert out['criterion_sha256']==canonical(graph[node])
                record['criterion_sha256']=out['criterion_sha256']
            nodes[node]=record
    return save('equivalence-024',dict(revision='CR-F2-005',baseline=inst['baseline'],candidate=inst['candidate'],parent=inst['parent'],installation=selected,recalculator=ref(Path(__file__).resolve()),nodes=nodes,original_plans=list(plans.values()),external_pins=external,excluded_affected=['General context, context-backed planning, learned model, CASE CLI, workspace, and benchmark-matrix staging paths need same-version execution or a separately measured partial association.','All F5 site decisions.'],scope='Actual original observations on the named unchanged native member families only.'))


if __name__=='__main__':print(verify())
