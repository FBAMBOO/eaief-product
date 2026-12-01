"""Audit source-fidelity implications of CLI escape handling in four already sealed regressions."""
from collections import Counter
from hashlib import file_digest
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_literal_gate_030 import BASE,MODEL,decode,vocabulary
from verify_system_original_quality_025 import load
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable


def run():
    vocab=vocabulary(MODEL);historical={}
    with MODEL.open('rb') as f:weights=file_digest(f,'sha256').hexdigest()
    for v in ('030','031','032','033'):
        path=OUT.parent/f'remediation-{v}/gate/end.json';sealed=ref(path);end=read(checked(sealed));reg=read(checked(end['registration']))
        pinned=read(checked(reg['sources']['fixed']['parent']))['model_sha256'];assert pinned==weights
        regimes={}
        for m in ('fixed','free'):
            counts={};bad=[]
            for (task,a,seed),(h,row,_,_) in sorted(load(end['regimes'][m]['rows']).items()):
                observed=decode(row['receipt']['body']['prompt'],vocab);echo=row['delivery']['response']['prompt'].encode()
                assert observed==echo
                same=observed==row['prompt'].encode();counts.setdefault(a,Counter()).update(n=1,matching_render=int(same),matching_echo=1)
                if not same:bad.append(dict(task=task,arm=a,seed=seed,raw=h))
            regimes[m]=dict(counts=counts,changed=bad)
        historical[v]=dict(sealed=sealed,regimes=regimes)
    return immutable(BASE/'review/historical-native-fidelity.json',dict(program=ref(Path(__file__).resolve()),model_sha256=weights,
        decoder=ref(Path(__file__).with_name('verify_system_native_render_bytes.py')),panels=historical))


if __name__=='__main__':print(run())
