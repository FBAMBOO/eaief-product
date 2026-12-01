"""Read native U09 effects, role responses, and observation pairs from the two registered runs."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT, OUT, checked, read, ref, save, classify


def verify():
    base=OUT.parent/'release-021'
    first=base/'score-workspace/run-001'
    second=base/'u09-permissions/run-002'
    a,b=read(first/'execution.json'),read(second/'execution.json')
    pa,pb=read(checked(a['registration'])),read(checked(b['registration']))
    assert a['candidate']==pa['candidate']==b['candidate']==pb['candidate']
    assert pa['registered_at']<=a['started_at']<=a['ended_at']<pb['registered_at']<=b['started_at']<=b['ended_at']
    assert set(a['exit_codes'].values())=={0} and b['exit']==0
    raw=[*a['raw'],*b['raw']]
    for pin in raw: checked(pin)
    flag=read(first/'flags.json')
    checked(flag['source'])
    native=read(first/'browser/backend.json')
    obs=read(first/'browser/checks.json')
    value={r['case']:r['actual'] for r in obs}
    assert len(obs)==len(value)==29 and all(r['expected']==r['actual'] for r in obs)
    assert native['run']['index_sha256']==value['independent expected index'] and native['run']['population']==value['actual browser command result']==value['trace links original observations']==16
    assert native['snapshot']==value['independently read encrypted backup'] and native['recovery']==value['native recovery activation'] and native['rollback_revision']==value['independent config rollback'][0]
    roles=native['native_audit']
    assert {r[0] for r in roles if r[-1]=='OK' and r[1] in ('config_propose','config_validate','config_activate')}=={'ops-admin','ops-check','ops-release'}
    for command in ('config_activate','restore_enable_traffic'):
        assert {r[-1] for r in roles if r[1]==command}=={'OK','APPROVAL_REQUIRED'}
    assert value['keyboard business submission']==200 and value['old browser action returns conflict']==409 and value['bad input exposed as actionable error']==400
    assert value['loading and partial rendered'] and value['actual CSV download'] and value['cost unknown surfaced']==16 and value['different downstream states']==['blocked','completed','failed','not_run','timeout']
    for case in ('withdrawn principal denied in CLI','withdrawn principal denied CSV','foreign tenant export refused','unassigned caller refused','read-only evaluator role denied replay'):
        assert value[case]==403
    assert len(flag['http'])==7 and {row['id']:row for row in flag['cli_rows']}=={x['row']['id']:x['row'] for x in flag['http'].values()}
    for name,entry in flag['http'].items():
        row=entry['row']
        flags=entry['operations']['differences']['observed_prohibited']
        expected={k:int(name=='positive-count-'+k) for k in flags}
        assert len(flags)==6 and flags==expected
        assert row['summary']['population']==16 and row['summary']['score']==(None if sum(flags.values()) else 1)
        assert row['state']==('partial' if sum(flags.values()) else 'verified')
    ch=read(second/'channels.json')
    for mode in ('api','cli'):
        c=ch[mode]
        assert c['empty']['status']==200 and c['empty']['body']['state']=='empty' and c['empty']['body']['items']==[]
        assert c['denied']['status']==403 and c['undeclared']['status']==400
        assert c['ordinary']['status']==200
    assert ch['api']['ordinary']['body']['items']==ch['cli']['ordinary']['body']['items']
    ui=read(second/'browser.json')
    assert ui['empty']['status']==200 and ui['empty']['rows']==[] and ui['empty']['state']=='empty'
    assert ui['ordinary']['status']==403 and ui['ordinary']['request']['operation']=='config_activate' and 'set_status' not in ui['ordinary']['options']
    db=read(second/'persistent.json')
    assert set(db['before'])=={'live','history','stages','requests','recovery'} and db['before']==db['after']
    failed=second.parent/'run-001/execution.json'
    old=ref(failed) if failed.exists() else None
    nodes={}
    graph={x['id']:x for x in read(ROOT/'baseline-revisions/CR-F2-005/dispatch/dag.json')['nodes']}
    note='29 original display and action comparisons plus physical source, version, score, configuration, restoration, and role observations. The six required user states were observed, keyboard submission returned 200, three ordinary interfaces agreed on authorized data and denial, the six individual source risk counters each yielded null score, and all five persistent state tables were unchanged after unauthorized submissions.'
    classify(nodes,graph,'W11-U09','PASS',note,ref(second/'persistent.json'))
    return save('evaluation-workspace-021',dict(revision='CR-F2-005',candidate_sha256=read(ROOT/'baseline-revisions/CR-F2-005/manifest.json')['candidate_sha256'],registration=a['registration'],execution=ref(second/'execution.json'),recalculator=ref(Path(__file__).resolve()),nodes=nodes,prior_observer_attempt=old,run_binding=dict(candidate=pa['candidate'],dataset=flag['source'],runner=pa['driver'],raw=[*raw,pb['driver'],b['registration'],ref(first/'execution.json')],registered_at=pa['registered_at'],started_at=a['started_at'],ended_at=b['ended_at'],window_sources=[a['registration'],b['registration'],ref(first/'execution.json'),ref(second/'execution.json')],isolation='Two separately registered browser, loopback API, CLI runs against isolated local databases.',data_origin='SYNTHETIC')))


if __name__=='__main__':print(verify())
