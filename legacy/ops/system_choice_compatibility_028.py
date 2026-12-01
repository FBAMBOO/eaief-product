"""Replay four original 025 authorization/source envelopes sequentially on fresh 025 and 028 services."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_choice_regression_025 as trial
from system_source_acceptance import BASE, ROOT, read, ref, save, now

BASELINE = BASE/'remediation-025/quality'
DEST = BASE/'remediation-028/ordinary-choice'
SELECTION=[(mode,'T-AC-04',variant,42) for mode in ('fixed','free') for variant in ('baseline','D_no_compression')]


def register(folder):
    sources=[]
    for mode,task,variant,seed in SELECTION:
        original=BASELINE/mode
        matches=[]
        for file in sorted(original.glob('worker-*.sqlite')):
            with closing(sqlite3.connect(file.as_uri()+'?mode=ro',uri=True)) as db:
                found=db.execute('select raw,sha256 from cells where task=? and variant=? and seed=?',(task,variant,seed)).fetchone()
            if found:
                matches.append((file,found))
        [(file,(raw,sha))]=matches
        assert sha256(raw).hexdigest()==sha
        # Free workers may still be committing other cells. Preserve this committed row's exact byte stream.
        local=folder/f'{mode}-{variant}-025.json'
        with local.open('xb') as dest:
            dest.write(raw)
        parent=BASE/f'evaluation/decision-matrix-{mode}-024'
        original_model=read(parent/'result.json')
        row=read(local)
        assert row['receipt']['task']==task+'.'+variant and row['receipt']['body']['seed']==seed
        parents=[]
        for dbref in original_model['rows']:
            with closing(sqlite3.connect((ROOT/dbref['path']).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
                data=db.execute('select raw,sha256 from cells where task=? and variant=? and seed=?',(task,variant,seed)).fetchone()
            if data:
                assert sha256(data[0]).hexdigest()==data[1]==row['parent_raw_sha256']
                parents.append(dbref)
        [parent_worker]=parents
        sources.append(dict(key=[mode,task,variant,seed],original_worker=file.relative_to(ROOT).as_posix(),raw=ref(local),
                            original_protocol=ref(original/'protocol.json'),parent_protocol=ref(parent/'protocol.json'),
                            parent_worker=parent_worker,parent_row=row['parent_raw_sha256']))
    permits={ver:ref(BASE/f'release-{ver}/candidate/EAIEF-REF.zip') for ver in ('025','028')}
    save(folder/'protocol.json',dict(registered_at=now(),runner=ref(Path(__file__).resolve()),data_origin='SYNTHETIC',
         candidates=permits,source_rows=sources,prior_service=ref(BASE/'remediation-028/review/service-entrypoint.json'),
         sample='One ordinary original task and one seed. Four cells cross a baseline without retrieval and nine recorded operations including typed retrieval with fixed and natural source length. No answer-based selection.',
         criterion='Prepare/reopen the authorized original input, render its exact options, send a real tokenized request, match the local response and receipt, then withdraw the source grant and attempt a fresh send. No downstream action is measured.',concurrent_model_processes=1))


def worker(home,folder,version):
    sys.path[:0]=[str(home/'src'),str(home/'tests/context')]
    from context_fixture import authority
    from native_model import LocalModel
    from eaief.context import ContextService

    reg=read(folder/'protocol.json')
    product=folder/version
    product.mkdir()
    meter=LocalModel(home/'.runtime/verified',trial.TMP/'e3q11-llama',trial.TMP/'eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf')
    with meter.server() as infer:
        for mode in ('fixed','free'):
            directory=product/mode
            directory.mkdir()
            group=[s for s in reg['source_rows'] if s['key'][0]==mode]
            cases=[]
            for s in group:
                _,task,variant,_=s['key']
                old=read(ROOT/s['raw']['path'])
                [item]=old['evidence']
                source={k:item[k] for k in ('kind','text','unit','scope','root','known','valid_from','valid_until','approved')}
                source['tenant']='A'
                title=task+'.'+variant
                question=json.loads(old['prompt'].split('\nQuestion:\n')[1].split('\nOptions:\n')[0])
                cases.append(dict(case=title,question=question,options=['A','B','C'],unit='choice',snap={'items':[source]},
                                  req=dict(tenant='A',scope=title,epoch=4,as_of=18,required=['value'])))
            with TemporaryDirectory(prefix='choice-paired-',ignore_cleanup_errors=True) as tmp:
                with authority(home/'.runtime/verified',trial.TMP/'eaief-dev-51fad9a6/core-pg/pgsql/bin',Path(tmp),cases) as access:
                    access['handler'][0]=lambda task,strategy,body:infer(body)
                    service=ContextService(access['catalog'],access['gate'],directory/'contexts.sqlite',meter.tokenize,access['resolve_credential'])
                    for s,case in zip(group,cases,strict=True):
                        old=read(ROOT/s['raw']['path'])
                        held=old['receipt']['body']
                        task=case['case']
                        controls={k:held[k] for k in ('seed','temperature','grammar','stop')}
                        access['grant'](task,2,dict(choice_options=old['options'],prompt_suffix='',model_options=controls))
                        instant=int(time())
                        grant=access['catalog'].resolve('@context/analyst/'+task,'context_grant',instant,instant)
                        assert grant['status']=='fact' and 'rate_comparison' not in grant['value']
                        handle=service.prepare(task,case['question'],'full')
                        packet=service.reopen(handle)
                        begin=len(access['receiver'])
                        delivery=service.deliver(handle)
                        [raw]=access['receiver'][begin:]
                        access['grant'](task,3,dict(allow=False))
                        denied=[]
                        for operation in (service.reopen,service.deliver):
                            try:
                                operation(handle)
                            except PermissionError as error:
                                denied.append(str(error))
                            else:
                                raise AssertionError('Withdrawn source remained available')
                        assert len(access['receiver'])==begin+1
                        reveal={k:v for k,v in grant['value'].items() if k not in ('port','expires')}
                        save(directory/(s['key'][2]+'.json'),dict(key=s['key'],version=version,authority=reveal,grant_pin=grant['evidence']['sha256'],
                             source=packet['documents'],reference=handle,question=case['question'],question_options=old['options'],
                             prompt=packet['prompt'],delivery=delivery,receiver=raw,withdrawn=denied,arrivals_after_withdrawal=0))


def run():
    DEST.mkdir(parents=True,exist_ok=True)
    number=1
    while (DEST/f'run-{number:03d}').exists():
        number+=1
    folder=DEST/f'run-{number:03d}'
    folder.mkdir()
    register(folder)
    reg=ref(folder/'protocol.json')
    sys.path.insert(0,str(ROOT/'tests/reference_revision/f4'))
    import candidate_env
    started=now()
    try:
        for version in ('025','028'):
            with TemporaryDirectory(prefix='choice-reference-',ignore_cleanup_errors=True) as tmp:
                home=Path(tmp).resolve()
                candidate_env.CANDIDATE=ROOT/read(folder/'protocol.json')['candidates'][version]['path']
                candidate_env.stage(home,'trial')
                p=subprocess.run([trial.SERVICE,'-I','-B','-X','utf8',__file__,'worker',home,folder,version],cwd=home,capture_output=True,timeout=260)
                (folder/f'{version}.log').write_bytes(p.stdout+p.stderr)
                p.check_returncode()
        save(folder/'end.json',dict(registration=reg,started=started,ended=now(),raw=[ref(p) for p in sorted(folder.rglob('*')) if p.is_file()]))
    except Exception as err:
        save(folder/'failure.json',dict(registration=reg,started=started,ended=now(),error=str(err)))
        raise
    print(folder)


if __name__=='__main__':
    if len(sys.argv)>1:
        worker(Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4])
    else:
        run()
