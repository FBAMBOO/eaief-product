"""Resume the sealed blind design after the native runner failed importing an unused DPAPI library."""
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_retrieval_seal_031 import BASE
from verify_system_root_causes_025 import immutable
from verify_system_reuse import checked,read,ref


def run():
    initial=BASE/'blind-native'
    reg=ref(initial/'registration.json')
    driver=checked(read(checked(reg))['runner'])
    logs=sorted((initial/'030').glob('lane-*.log'))
    assert len(logs)==3 and all(b"No module named 'win32crypt'" in log.read_bytes() for log in logs)
    assert not list(initial.rglob('lane-*.sqlite'))
    original=driver.read_text('utf8')
    old="from verify_system_policy_seal import now,wire\nfrom verify_system_retrieval_seal_031 import BASE,PANEL"
    new="""from datetime import datetime, timezone
def now():return datetime.now(timezone.utc).isoformat()
def wire(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
BASE=Path(__file__).resolve().parents[1]
PANEL=BASE/'blind'"""
    assert original.count(old)==1
    target=BASE/'blind-native-retry';target.mkdir(exist_ok=True)
    adapted=original.replace(old,new).replace("RUN=BASE/'blind-native'","RUN=BASE/'blind-native-retry'").replace(
        'sys.path.insert(0,str(Path(__file__).resolve().parent))',
        'sys.path.insert(0,str(Path(__file__).resolve().parents[5]/"ops"))')
    path=target/'runner.py';data=adapted.encode()
    if not path.exists():path.write_bytes(data)
    assert path.read_bytes()==data
    immutable(target/'recovery.json',dict(original_registration=reg,prior_driver=ref(driver),failures=[ref(p) for p in logs],
        runner=ref(path),adapter=ref(Path(__file__).resolve()),reason='Native Python lacks the DPAPI answer-custody library. All workers stopped before their first SQLite result or model call. The native worker only needs canonical bytes and UTC timestamps. No gold, corpus, option, decision, model, quota or acceptance rule was changed.'))
    subprocess.run([sys.executable,'-I','-B','-X','utf8',path],check=True)


if __name__=='__main__':run()
