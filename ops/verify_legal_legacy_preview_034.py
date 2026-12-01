"""Verify two authorized cold preview receipts and both original and observed physical stores."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile
import rfc8785

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import finish
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent
AREA=BASE/'remediation-034/ordinary-source-N'
SELF=Path(__file__).resolve()


def data(path):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        assert db.execute('pragma integrity_check').fetchone()==('ok',)
        tables=('object_head','object_revision','legacy_original','information_revision','migration_event')
        return {t:db.execute('select * from '+t+' order by rowid').fetchall() for t in tables}


def verify():
    end=ref(AREA/'end.json');e=read(checked(end));reg=e['registration'];plan=read(checked(reg))
    candidate=ref(BASE/'release-034/candidate/EAIEF-REF.zip')
    assert plan['candidate']==e['candidate']==candidate
    checked(plan['prior']);checked(plan['driver'])
    case=next(n['detail'] for n in read(checked(plan['dag']))['nodes'] if n['id']=='SYS-T-AC02-N')
    assert "legal old version read-only migration" in case['assertions']
    link1,link2,store=e['raw'];d=[read(checked(p)) for p in (link1,link2)]
    source=read(checked(plan['sample']))['input'];oldstore=data(checked(plan['source']));newstore=data(checked(store))
    assert oldstore==newstore and len(newstore['legacy_original'])==1 and not newstore['migration_event']
    assert json.loads(newstore['legacy_original'][0][-1])==source
    assert plan['registered_at']<=e['started']<=d[0]['started']<=d[0]['ended']<=d[1]['started']<=d[1]['ended']<=e['ended']
    assert d[0]['pid']!=d[1]['pid'] and d[0]['preview']==d[1]['preview'] and d[0]['source']==d[1]['source']==source
    physical={'registry.sqlite':store['sha256']}
    assert e['before']==e['after']==physical=={p.name:sha256(p.read_bytes()).hexdigest() for p in checked(store).parent.iterdir()}
    parent=ref(BASE/'release-033/candidate/EAIEF-REF.zip');members=('src/eaief/registry/__init__.py','src/eaief/registry/schema.sql')
    with ZipFile(checked(parent)) as old,ZipFile(checked(candidate)) as z:
        assert all(z.read(m)==old.read(m) for m in members)
        code={m:sha256(z.read(m)).hexdigest() for m in members}
    expected=dict(source,schema_version='2.0',revision=source['revision']+1)
    for r in d:
        p=r['preview']
        assert r['registration']==reg and r['candidate']==candidate and r['before']==r['after']==physical
        assert r['connections']==[dict(mode=['ro'],target_matches=True)]*2
        assert p['after']==expected and (p['before_sha'],p['after_sha'])==tuple('sha256:'+sha256(rfc8785.dumps(x)).hexdigest() for x in (source,expected))
    evidence=immutable(AREA/'independent-review.json',dict(program=ref(SELF),registration=reg,execution=end,candidate=candidate,
        prior_candidate_with_identical_registry=parent,matched_members=code,original_case='SYS-T-AC02-N',source=plan['source'],
        fixture=store,independent_processes=2,actual_ordinary_product_reads=2,actual_read_only_previews=2,read_only_connections=4,
        changed_database_or_directory_contents=0,persisted_migration_events=len(newstore['migration_event']),source_revision=source['revision'],
        planned_revision=expected['revision'],source_schema=source['schema_version'],preview_schema=expected['schema_version'],
        ordinary_result='PASS',whole_original_case='PARTIAL',remaining='Specialist original N provenance, corresponding source and receipt inventory on this candidate.'))
    detail='The legitimate original v1 object was read and previewed by two new product interpreters; all four connections opened the authorized fixture read-only, its entire directory remained byte-identical, and zero migration events persisted. The remaining original N specialist conditions remain open.'
    return finish('source-legal-preview-034',SELF,reg,end,[(n,'PARTIAL',detail,evidence) for n in ('SYS-T-AC02-N','W12-A02')],
        plan['source'],[evidence,plan['sample'],plan['dag'],plan['prior'],*e['raw']],d[0]['started'],d[1]['ended'],[reg,end,link1,link2],
        'Two fresh 034 service processes reading an authorized synthetic local legacy registry and returning a v2 preview.')


if __name__=='__main__':print(verify())
