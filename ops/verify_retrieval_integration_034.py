"""Independently reopen the integrated package, cold lifecycles and bounded local host evidence."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_install_receipts_029 import CHOICES,LOCK,WS,inventory
from verify_system_observed import finish
from verify_system_reuse import OUT,ROOT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent
AREA=BASE/'remediation-034'
RELEASE=BASE/'release-034'
HOST='tests/context/native_model.py'
FRAMED='src/eaief/context/framed_choice.py'
SELF=Path(__file__).resolve()


def lifecycle(mode,manifest,index,archive):
    x=RELEASE/'installation/034'/mode
    end=read(x/'complete.json')
    assert (end['release'],end['mode'],end['clean_install_removed'])==('034',mode,True)
    names=('installation.json','browser.json','browser-attach.json','before-close.json','after-close.json')
    assert set(names)==set(end['results']) and all(checked(end['results'][n])==x/n for n in names)
    ins,browser,attached,before,after=(read(x/n) for n in names)
    view,setting={'registered':('U01','explicit relative paths'),'isolated':('U04','product runtime defaults')}[mode]
    assert ins['setting']==setting and ins['candidate_sha256']==archive['sha256'] and ins['inventory_sha256']==index
    assert ins['validated_members']==len(manifest) and ins['launcher_sha256']==manifest['ops/open_workspace.py']
    assert ins['at']<browser['at']<attached['at']<end['at']
    for window in (browser,attached):
        assert (window['view'],window['host'],window['port'])==(view,'127.0.0.1',before['loopback_port'])
        assert window['browser'] and 'EAIEF' in window['title']
        assert dict(window['responses'])=={r:200 for r in ('/workspace/'+view,'/api/session','/api/views','/api/views/'+view)}
    exits=read(x/'native-exits.json')
    assert set(exits)=={'powershell','supervisor','worker'} and all(s['exit']==0 for s in exits.values())
    chain={r['pid']:r['ppid'] for r in before['processes']}
    assert before['parent']==exits['powershell']['pid']==chain[exits['supervisor']['pid']]
    assert exits['supervisor']['pid']==chain[exits['worker']['pid']]
    pids={c['pid'] for c in before['clusters']}
    assert len(pids)==after['native_postmasters']>0 and pids==set(after['native_pids'])
    assert after['tracebacks']==after['exit']==after['stderr_bytes']==0 and not after['remaining_browser_descendants']
    assert all(after[k] for k in ('all_service_processes_exited','listener_closed','session_removed','private_workspace_removed','pg_data_and_private_root_removed'))
    return dict(start=ins['at'],end=end['at'],view=view,setting=setting,receipt=ref(x/'complete.json'),
                exits=ref(x/'native-exits.json'),services=len(pids),shutdown=True)


def host_proof(archive):
    retry=ref(AREA/'installed-host-retry/retry.json');original=read(checked(retry))
    checked(original['prior_failure']);checked(original['prior']);checked(original['runner'])
    bundle=ref(AREA/'installed-host-retry/end.json');e=read(checked(bundle))
    r=read(checked(e['registration']));d=read(checked(e['raw']))
    assert d['registration']==e['registration'] and d['candidate']==r['candidate']==archive
    assert d['literal_vs_newline'][0]!=d['literal_vs_newline'][1]
    assert [row['profile'] for row in d['profiles']]==['default','choice-1024-2']
    metrics={}
    for i,row in enumerate(d['profiles']):
        response=row['response']['response'];exact=row['exact_1022'];sent,=row['receiver']
        assert any(doc['text']==r['record'] for doc in row['documents'])
        assert response['prompt']==row['prompt'] and response['truncated'] is False
        assert row['response']['input_tokens']==len(row['token_ids'])==response['tokens_evaluated']
        assert sent['body']['prompt']==row['token_ids'] and sent['body']['n_predict']==row['response']['output_cap']==2
        assert sent['sha256']==row['response']['body_sha256']
        assert exact['tokens_evaluated']==1022 and exact['tokens_predicted']==2 and exact['stop_type']=='eos'
        assert exact['truncated']==(not i) and row['closed'] and row['withdrawn'] and row['withdrawal_http_calls']==0
        resource=row['resource'];assert resource['requested']==(1025 if i else 1024)
        assert sum(e['port']==resource['port'] and e['request'].startswith('POST') for e in row['transport'])==2
        assert sum(e['request'].startswith('GET /props') for e in row['transport'])==i
        assert row['refused_1023']['http_calls']==0 if i else row['refused_1023'] is None
        metrics[row['profile']]=dict(launch_argument=resource['requested'],literal_native_echo=True,logical_input=exact['tokens_evaluated'],
            logical_output=exact['tokens_predicted'],native_truncated=exact['truncated'],stop=exact['stop_type'],
            listener_closed=True,withdrawn_posts=0,over_budget_posts=0 if i else None)
    return dict(seal=bundle,raw=e['raw'],profiles=metrics,observer_retry=retry)


def installation():
    impact=read(RELEASE/'impact.json');archive=ref(RELEASE/'candidate/EAIEF-REF.zip')
    parent=ref(BASE/'release-033/candidate/EAIEF-REF.zip')
    assert impact['candidate']==archive and impact['parent']==parent
    plan=read(checked(impact['build']));checked(impact['builder'])
    staged=ref(AREA/'host-staging/member-review.json');s=read(checked(staged))
    assert plan['previous']==parent['sha256'] and plan['candidate_sha256']==archive['sha256'] and s['base']==parent
    with ZipFile(checked(parent)) as old,ZipFile(checked(archive)) as z:
        prior,now=inventory(old),inventory(z)
        assert set(now)==set(prior)|{FRAMED} and FRAMED not in prior and len(now)==plan['files']
        changed={k for k in now if k not in prior or z.read(k)!=old.read(k)}
        assert changed=={CHOICES,FRAMED,HOST,LOCK,WS}
        assert checked(s['staged_member']).read_bytes()==z.read(HOST)
        assert {a['path']:(a.get('before'),a['after']) for a in plan['changed']}=={k:(prior.get(k),now[k]) for k in changed}
        assert plan['byte_identical']=={k:v for k,v in now.items() if k not in changed}
        before,after=json.loads(old.read(LOCK)),json.loads(z.read(LOCK))
        assert before['added'][CHOICES]==prior[CHOICES] and after['added'][CHOICES]==now[CHOICES]
        before['added'][CHOICES]=now[CHOICES]
        assert FRAMED not in before['added'] and after['added'][FRAMED]==now[FRAMED]
        before['added'][FRAMED]=now[FRAMED]
        # Hosts first tracked by the development lock may be listed as added modules
        # or as a replacement for an existing archive member.
        if HOST in after['replacements'] and HOST not in before['replacements']:
            replacement=after['replacements'][HOST]
            assert replacement['development_sha256']==now[HOST] and prior[HOST] in replacement.values()
            before['replacements'][HOST]=replacement
        if HOST in after['added'] and HOST not in before['added']:
            assert after['added'][HOST]==now[HOST];before['added'][HOST]=now[HOST]
        assert before==after and old.read(WS).count(prior[LOCK].encode())==1
        assert old.read(WS).replace(prior[LOCK].encode(),now[LOCK].encode())==z.read(WS)
        index=sha256(z.read('inventory.json')).hexdigest()
        basis='integrations/20261126/W12-T08-context-v2/build.json'
        assert sha256(z.read(basis)).hexdigest()==after['base_sha256']
        expected_host=json.loads(z.read(basis))['base_components'][HOST]
        assert HOST not in after['replacements'] and expected_host==prior[HOST]!=now[HOST]
    ok=lifecycle('registered',now,index,archive);ok['status']='PASS'
    failed=RELEASE/'installation/034/isolated'
    failed_install=ref(failed/'installation.json');launch=read(checked(failed_install));stderr=ref(failed/'stderr.log')
    assert launch['candidate_sha256']==archive['sha256'] and launch['inventory_sha256']==index and launch['validated_members']==len(now)
    assert launch['setting']=='product runtime defaults' and launch['at']>ok['end']
    error=checked(stderr).read_text(encoding='utf8').splitlines()
    assert any('check_base(reviewed=reviewed)' in s for s in error)
    assert error[-1]=='ValueError: Workspace component changed: native_model.py'
    assert not (failed/'complete.json').exists() and not (failed/'browser.json').exists()
    modes=dict(registered=ok,isolated=dict(start=launch['at'],status='FAIL',setting=launch['setting'],installation=failed_install,
               error=error[-1],stderr=stderr,expected_base_host_sha256=expected_host,installed_host_sha256=now[HOST],
               development_lock_has_replacement=False,completed_lifecycle=False))
    host=host_proof(archive)
    pins=[]
    for name in ('subscriber-ordinary.json','subscriber-integration.json'):
        pin=ref(BASE/'remediation-033/review'/name);assert read(checked(pin))['candidate']==parent
        pins.append(pin)
    readers=ref(BASE/'remediation-033/subscriber/attempt-001/imports.json');loaded=read(checked(readers))
    assert loaded['choice_module_python_calls']=={}
    for name,h in loaded['loaded'].items():
        if name in now:assert now[name]==prior[name]==h
        else: assert ref(ROOT/name)['sha256']==h
    for name in ('adapters/engineering/__init__.py','adapters/engineering/subscription.sql','adapters/engineering/policy.sql',
                 'adapters/engineering/build.py','adapters/engineering/verify.py','src/eaief/planning/__init__.py'):
        assert now[name]==prior[name]
    return immutable(AREA/'review/installation.json',dict(program=ref(SELF),candidate=archive,parent=parent,impact=ref(RELEASE/'impact.json'),
        members=len(now),inventory_sha256=index,changes=sorted(changed),modes=modes,host=host,staged=staged,
        disposition='HOLD_INSTALLATION',reason='The isolated default launcher rejected its own native host member against the original reviewed base hash. The registered launch completed.',
        subscriber_reuse=dict(scope='Unchanged ordinary subscriber and restart implementation; prior measurements retain their original subject.',
                              inspected_imports=readers,prior_observations=pins)))


def qualification():
    from verify_system_retrieval_gate_034 import verify
    score=verify();grade=read(checked(score));reg,end=grade['registration'],grade['sealed']
    plan,result=read(checked(reg)),read(checked(end))
    assert plan['candidate']==result['candidate']==grade['candidate']==ref(RELEASE/'candidate/EAIEF-REF.zip')
    assert result['registration']==reg and grade['margin']==-.05
    windows=[];raw=[score,grade['program'],plan['source_builder']]
    for mode in ('fixed','free'):
        group=grade['regimes'][mode];snap=result['regimes'][mode]
        assert group['per_arm']==72 and len(group['keys'])==144 and group['noninferior']==(group['paired_ci95'][0]>=-.05)
        raw.extend(snap['sources']+snap['rows'])
        for item in snap['rows']:
            with closing(sqlite3.connect(checked(item).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
                assert db.execute('pragma integrity_check').fetchone()==('ok',)
                start,stop=db.execute('select min(started),max(finished) from cells').fetchone()
            windows.append((start,stop,item))
    passed=all(grade['regimes'][m]['noninferior'] for m in ('fixed','free'))
    assert passed==grade['all_noninferior']
    start=min(s for s,_,_ in windows);stop=max(e for _,e,_ in windows)
    assert plan['registered_at']<=start<=stop<=result['finished']
    description=('Both original budget regimes met their registered noninferiority criterion.' if passed
                 else 'The integrated candidate missed the original noninferiority criterion in one or both budget regimes.')
    return finish('model-qualification-034',SELF,reg,end,[('TRIAL-I-EVALUATION','PARTIAL' if passed else 'FAIL',description,score)],
        plan['public_metadata'],raw,start,stop,[reg,end,*[p for s,e,p in windows if s==start or e==stop]],
        'Separately installed 034 candidate on the frozen synthetic corpus and original two-arm, three-seed, 24-task paired gate.')


if __name__=='__main__':print({'installation':installation,'qualification':qualification}[sys.argv[1]]())
