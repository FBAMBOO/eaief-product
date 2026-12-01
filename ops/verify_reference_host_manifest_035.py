"""Verify both 035 workspace lock selections, real native host receipts and both cold UI lifecycles."""
from hashlib import sha256
import json
from pathlib import Path
import posixpath
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_install_receipts_029 import LOCK,WS,inventory
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent;REL=BASE/'release-035';AREA=BASE/'remediation-035'
HOST='tests/context/native_model.py'
BACKUP=Path(LOCK).with_name('reviewed_native_model.py').as_posix()
WORKSPACE=Path(LOCK).parent.as_posix()
REVIEWED='integrations/20261126/W12-T08-context-v2'


def cold(mode,archive,index,members):
    base=REL/'installation/035'/mode
    seal=ref(base/'complete.json');end=read(checked(seal))
    assert (end['release'],end['mode'],end['clean_install_removed'])==('035',mode,True)
    names=('installation.json','browser.json','browser-attach.json','before-close.json','after-close.json')
    assert set(end['results'])==set(names) and all(checked(end['results'][n])==base/n for n in names)
    start,first,second,before,after=[read(base/n) for n in names]
    assert start['candidate_sha256']==archive['sha256'] and start['inventory_sha256']==index
    assert start['validated_members']==len(members) and start['launcher_sha256']==members['ops/open_workspace.py']
    assert start['at']<first['at']<second['at']<end['at']
    view,setting={'registered':('U01','explicit relative paths'),'isolated':('U04','product runtime defaults')}[mode]
    assert start['setting']==setting
    for obs in (first,second):
        assert (obs['view'],obs['host'],obs['port'])==(view,'127.0.0.1',before['loopback_port'])
        assert obs['browser'] and 'EAIEF' in obs['title'] and dict(obs['responses'])=={k:200 for k in ('/workspace/'+view,'/api/session','/api/views','/api/views/'+view)}
    exits=ref(base/'native-exits.json');procs=read(checked(exits))
    assert set(procs)=={'powershell','supervisor','worker'} and all(p['exit']==0 for p in procs.values())
    parents={p['pid']:p['ppid'] for p in before['processes']}
    assert before['parent']==procs['powershell']['pid']==parents[procs['supervisor']['pid']]
    assert procs['supervisor']['pid']==parents[procs['worker']['pid']]
    pids={c['pid'] for c in before['clusters']}
    assert len(pids)==after['native_postmasters']>0 and pids==set(after['native_pids'])
    assert not after['remaining_browser_descendants'] and after['tracebacks']==after['stderr_bytes']==after['exit']==0
    assert all(after[k] for k in ('listener_closed','session_removed','private_workspace_removed','pg_data_and_private_root_removed','all_service_processes_exited'))
    return dict(status='PASS',view=view,setting=setting,start=start['at'],end=end['at'],complete=seal,exits=exits)


def verify():
    impact=read(REL/'impact.json');archive=ref(REL/'candidate/EAIEF-REF.zip')
    assert archive==impact['candidate'] and impact['parent']==ref(BASE/'release-034/candidate/EAIEF-REF.zip')
    assert impact['historical_host_package']==ref(BASE/'release-033/candidate/EAIEF-REF.zip')
    build=read(checked(impact['build']));checked(impact['builder'])
    assert build['previous']==impact['parent']['sha256'] and build['candidate_sha256']==archive['sha256']
    with ZipFile(checked(archive)) as z,ZipFile(checked(impact['parent'])) as p,ZipFile(checked(impact['historical_host_package'])) as h:
        old,now=inventory(p),inventory(z);historical=inventory(h)
        assert set(now)==set(old)|{BACKUP} and BACKUP not in old and build['files']==len(now)
        changes={k for k in now if k not in old or z.read(k)!=p.read(k)}
        assert changes=={BACKUP,LOCK,WS} and z.read(BACKUP)==h.read(HOST)
        assert {c['path']:(c['before'],c['after']) for c in build['changed']}=={k:(old.get(k),now[k]) for k in changes}
        assert build['byte_identical']=={k:now[k] for k in now if k not in changes}
        prior=json.loads(p.read(LOCK));lock=json.loads(z.read(LOCK));entry=lock['replacements'][HOST]
        assert entry==dict(reviewed_file=Path(BACKUP).name,reviewed_sha256=historical[HOST],development_sha256=now[HOST])
        assert HOST not in prior['replacements'];prior['replacements'][HOST]=entry;assert lock==prior
        assert p.read(WS).count(old[LOCK].encode())==1 and p.read(WS).replace(old[LOCK].encode(),now[LOCK].encode())==z.read(WS)
        basis=REVIEWED+'/build.json';origin=json.loads(z.read(basis))
        assert now[basis]==lock['base_sha256'] and origin['base_components'][HOST]==historical[HOST]!=now[HOST]
        index=sha256(z.read('inventory.json')).hexdigest()
    folder=AREA/'installed-host';wreg=ref(folder/'workspace-registration.json')
    assert read(checked(wreg))['candidate']==archive
    audit={}
    for reviewed in (False,True):
        receipt=ref(folder/f'workspace-{int(reviewed)}.json');r=read(checked(receipt))
        assert r['passed'] and r['reviewed']==reviewed and r['registration']==wreg and r['candidate']==archive
        requested={LOCK:now[LOCK],basis:now[basis],REVIEWED+'/launch.py':origin['launcher_sha256'],REVIEWED+'/overlay.zip':origin['archive_sha256']}
        for name,digest in origin['base_components'].items():
            override=lock['replacements'].get(name)
            if override:
                assert override['reviewed_sha256']==digest
                if reviewed:name=posixpath.normpath(WORKSPACE+'/'+override['reviewed_file'])
                else:digest=override['development_sha256']
            requested[name]=digest
        if reviewed:
            router=WORKSPACE+'/reviewed_workflow.py';requested[router]=lock['added'][router]
        else:requested.update(lock['added'])
        assert set(requested)<=set(r['opened']) and all(r['observed_archive_sha256'][k]==v==now[k] for k,v in requested.items())
        assert set(r['opened'])&{HOST,BACKUP}==({BACKUP} if reviewed else {HOST})
        audit[str(reviewed)]=dict(receipt=receipt,verified_members=len(requested),matched=requested,
                                  actual_host=BACKUP if reviewed else HOST)
    host=ref(folder/'end.json');e=read(checked(host));cfg=read(checked(e['registration']));d=read(checked(e['raw']))
    assert d['registration']==e['registration'] and d['candidate']==cfg['candidate']==archive
    assert d['literal_vs_newline'][0]!=d['literal_vs_newline'][1]
    assert [s['profile'] for s in d['profiles']]==['default','choice-1024-2']
    results={}
    for i,s in enumerate(d['profiles']):
        exact=s['exact_1022'];req,=s['receiver'];ordinary=s['response']
        assert any(doc['text']==cfg['record'] for doc in s['documents'])
        assert s['prompt']==ordinary['response']['prompt'] and not ordinary['response']['truncated']
        assert s['token_ids']==req['body']['prompt'] and len(s['token_ids'])==ordinary['response']['tokens_evaluated']==ordinary['input_tokens']
        assert s['resource']['requested']==(1025 if i else 1024) and ordinary['body_sha256']==req['sha256'] and req['body']['n_predict']==2
        assert (exact['tokens_evaluated'],exact['tokens_predicted'],exact['stop_type'],exact['truncated'])==(1022,2,'eos',not i)
        assert s['closed'] and s['withdrawn'] and s['withdrawal_http_calls']==0
        assert sum(ev['request'].startswith('POST') and ev['port']==s['resource']['port'] for ev in s['transport'])==2
        assert s['refused_1023']['http_calls']==0 if i else s['refused_1023'] is None
        results[s['profile']]=dict(literal_echo=True,exact_1022_truncated=exact['truncated'],native_stop=exact['stop_type'],listener_closed=s['closed'],
            withdrawn_posts=0,oversize_posts=0 if i else None)
    modes={m:cold(m,archive,index,now) for m in ('registered','isolated')}
    assert modes['registered']['end']<modes['isolated']['start']
    return immutable(AREA/'review/installation.json',dict(program=ref(Path(__file__).resolve()),candidate=archive,parent=impact['parent'],
        impact=ref(REL/'impact.json'),historical_package=impact['historical_host_package'],change_count=len(changes),changed=sorted(changes),members=len(now),
        inventory_sha256=index,host=host,profiles=results,modes=modes,workspace_modes=audit,disposition='PASS_INSTALLED_REFERENCE_LIFECYCLE',
        scope='Installation, integrity, ordinary installed host and shutdown. The original model noninferiority gate is evaluated on its own registered subject.'))


if __name__=='__main__':print(verify())
