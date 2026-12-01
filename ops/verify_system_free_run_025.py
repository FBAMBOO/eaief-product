"""Replay all original natural-length source envelopes through the sealed 025 product."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import sleep
from contextlib import closing

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_choice_regression_025 as worker
from verify_system_reuse import checked,ref,read,OUT
from verify_system_blind_run_025 import write,now

BASE=OUT.parent/'remediation-025'
DIR=BASE/'quality/free'
ORIGINAL=OUT.parent/'evaluation/decision-matrix-free-024'


def started(mode):
    folder=BASE/'quality'/mode
    n=0
    for path in folder.glob('worker-*.sqlite'):
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
            n+=db.execute('select count(*) from cells').fetchone()[0]
    return n


def run():
    reg=DIR/'protocol.json';old=read(ORIGINAL/'protocol.json');result=read(ORIGINAL/'result.json')
    assert result['protocol']==ref(ORIGINAL/'protocol.json') and old['regime']=='free' and old['source_characters']=='natural'
    assert old['cost_ceiling']==dict(input_plus_output_tokens=1024,output_tokens=2,external_usd=0)
    if not reg.exists():
        write(reg,dict(registered_at=now(),candidate=ref(worker.ZIP),driver=ref(Path(__file__).resolve()),worker=ref(Path(worker.__file__).resolve()),
                       parent_protocol=result['protocol'],control=result['rows'],model_sha256=old['model_sha256'],oracle=old['preexisting_key'],regime='free',
                       source_characters=old['source_characters'],denominator=1008,cost_ceiling=old['cost_ceiling'],
                       design='Reopen the original free-budget submission for every task, variant and seed. Same natural-length source, choices, question, model and token ceiling. Source-ablation metadata is retained with its original scope. One sealed 025 receiver output per key; over-budget entries score zero.'))
    plan=read(reg);assert plan['driver']==ref(Path(__file__).resolve()) and plan['worker']==ref(Path(worker.__file__).resolve()) and plan['control']==result['rows']
    for f in [plan['candidate'],plan['parent_protocol'],plan['oracle'],*plan['control']]:checked(f)
    done=DIR/'end.json'
    if done.exists():
        assert all(checked(f) for f in read(done)['rows']);return ref(done)
    while started('fixed')<1008 or not (OUT.parent/'remediation-026/review/blind-recalculation.json').is_file():
        sleep(12)
    before=now()
    sys.path.insert(0,str(worker.ROOT/'tests/reference_revision/f4'))
    import candidate_env
    candidate_env.CANDIDATE=worker.ZIP
    with TemporaryDirectory(prefix='free025-',ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.stage(home,'trial')
        def execute(i):
            with (DIR/f'worker-{i}.log').open('ab') as log:
                subprocess.run([worker.SERVICE,'-I','-B','-X','utf8',str(Path(__file__).resolve()),'worker',home,str(i)],cwd=home,stdout=log,stderr=log,check=True)
        with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(execute,range(3)))
    assert started('free')==1008
    return write(done,dict(registration=ref(reg),replay_window_start=before,ended=now(),rows=[ref(f) for f in sorted(DIR.glob('worker-*.sqlite'))]))


if __name__=='__main__':
    if sys.argv[1:2]==['worker']:
        worker.OLD=ORIGINAL;worker.OUT=DIR
        worker.worker(Path(sys.argv[2]).resolve(),int(sys.argv[3]))
    else:print(run())
