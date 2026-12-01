"""Compare 035's real prompts tokenized by the cached 1.5B weight with all 033/1.5B native requests."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime,timezone
from hashlib import file_digest,sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_evaluation_choices import MODEL,TEMP
from verify_system_native_render_bytes import decode,vocabulary
from verify_system_reuse import OUT,ROOT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent;AREA=BASE/'remediation-036/weight-applicability'
TARGET=BASE/'remediation-035/gate';PREVIOUS=BASE/'remediation-033/model-1p5/gate'
SELF=Path(__file__).resolve()


def pin_file(p):
    with p.open('rb') as f:return file_digest(f,'sha256').hexdigest()


def load_gate(seal):
    end=read(checked(seal));plan=read(checked(end['registration']));assert plan['candidate']==end['candidate']
    keys={}
    for mode in ('fixed','free'):
        assert plan['sources'][mode]['frozen_fields']['cost_ceiling']==dict(input_plus_output_tokens=1024,output_tokens=2,external_usd=0)
        for pin in end['regimes'][mode]['rows']:
            with closing(sqlite3.connect(checked(pin).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
                for task,arm,seed,raw,h in db.execute('select task,variant,seed,raw,sha256 from cells'):
                    key=(mode,task,arm,seed);assert key not in keys and sha256(raw).hexdigest()==h
                    keys[key]=h,json.loads(raw)
    assert len(keys)==288
    return plan,keys


def verify():
    seals={'target':ref(TARGET/'end.json'),'historical':ref(PREVIOUS/'end.json')}
    new,native=load_gate(seals['target']);old,historical=load_gate(seals['historical'])
    assert new['host_profile']=='choice-1024-2' and set(native)==set(historical)
    assert new['candidate']==ref(BASE/'release-035/candidate/EAIEF-REF.zip') and old['candidate']==ref(BASE/'release-033/candidate/EAIEF-REF.zip')
    original=ref(BASE/'remediation-030/gate/registration.json');control=read(checked(original))
    for mode in ('fixed','free'):
        assert new['sources'][mode]['frozen_fields']==control['sources'][mode]['frozen_fields']==old['sources'][mode]['frozen_fields']
    source=read(checked(old['weight_supply']));weight=Path(source['cached']).resolve()
    assert weight.parent==MODEL.resolve().parent and weight.stat().st_size==source['expected_bytes']==old['research_model_bytes']
    assert pin_file(weight)==source['expected_sha256']==old['research_model_sha256']
    small=pin_file(MODEL);assert small==control['sources']['fixed']['frozen_fields']['model_sha256']!=old['research_model_sha256']
    with ZipFile(checked(new['candidate'])) as z:
        assert z.read('tests/context/native_model.py').count(b'"--stdin","--ids","--no-bos","--no-escape"')==1
    runtime=read(checked(old['runtime']))['llama'];exe=TEMP/'e3q11-llama/llama-tokenize.exe'
    exe_sha=pin_file(exe);assert any(x['path']==exe.name and x['sha256']==exe_sha for x in runtime['exe_files'])
    registration=AREA/'registration.json'
    reg=immutable(registration,dict(registered_at=read(registration)['registered_at'] if registration.exists() else datetime.now(timezone.utc).isoformat(),
        program=ref(SELF),seals=seals,frozen_original=original,source=old['weight_supply'],runtime=old['runtime'],tokenizer_sha256=exe_sha,
        weight_sha256=old['research_model_sha256'],weight_bytes=weight.stat().st_size,target_host=new['host_profile'],
        method='Tokenize every distinct exact UTF-8 prompt from all 288 real 035 0.5B native rows using 035 literal tokenizer flags and cached 1.5B GGUF. Compare the vectors, full non-prompt generation fields, source and original budget with 033 real 1.5B rows at each key. Record prior EOS and current 0.5B EOS distinctly. No new inference.'))
    target_prompts={sha256(v[1]['prompt'].encode()).hexdigest():v[1]['prompt'] for v in native.values()}
    rawfile=AREA/'native-tokenizer-observations.json'
    if not rawfile.exists():
        def tokenize(item):
            h,prompt=item
            result=subprocess.run([exe,'-m',weight,'--stdin','--ids','--no-bos','--no-escape'],input=prompt.encode(),capture_output=True,check=True,timeout=90)
            return h,json.loads(result.stdout)
        with ThreadPoolExecutor(max_workers=3) as pool: vectors=dict(pool.map(tokenize,sorted(target_prompts.items())))
        immutable(rawfile,dict(registration=reg,argv=['--stdin','--ids','--no-bos','--no-escape'],inputs_and_ids=vectors))
    obs=read(rawfile);assert obs['registration']==reg
    vectors=obs['inputs_and_ids'];assert set(vectors)==set(target_prompts)
    vocab=vocabulary(weight)
    for h,text in target_prompts.items():assert decode(vectors[h],vocab)==text.encode()
    groups={};by_key=[]
    for key in sorted(native):
        h,a=native[key];old_hash,b=historical[key]
        na,ob=a['receipt']['body'],b['receipt']['body'];nresp,oresp=a['delivery']['response'],b['delivery']['response']
        assert Path(nresp['model']).samefile(MODEL) and Path(oresp['model']).samefile(weight)
        prompt_sha=sha256(a['prompt'].encode()).hexdigest();ids=vectors[prompt_sha];projected=dict(na,prompt=ids)
        opts=lambda body:{k:v for k,v in body.items() if k!='prompt'}
        same_ctl=opts(na)==opts(ob);same_data=all(a[f]==b[f] for f in ('evidence','options','source_pins','operations','source_length'))
        within=len(ids)+na['n_predict']<=1024
        s=groups.setdefault(key[0],Counter());s.update(keys=1,identical_inputs=int(ids==ob['prompt']),different_inputs=int(ids!=ob['prompt']),
            equal_generation_controls=int(same_ctl),identical_projected_whole_wire_body=int(projected==ob),identical_source=int(same_data),projected_within_budget=int(within),
            old_1p5_observed_eos=int(oresp['stop_type']=='eos'),old_1p5_truncated=int(oresp['truncated']),
            new_0p5_observed_eos=int(nresp['stop_type']=='eos'),new_0p5_truncated=int(nresp['truncated']))
        by_key.append(dict(key=list(key),actual_035_0p5_row=h,actual_033_1p5_row=old_hash,prompt_sha256=prompt_sha,projected_tokens=len(ids),
            historical_input_tokens=len(ob['prompt']),same_tokens=ids==ob['prompt'],same_controls=same_ctl,same_source=same_data,
            projected_within_budget=within,historical_033_1p5_stop=oresp['stop_type'],actual_035_0p5_stop=nresp['stop_type']))
    return immutable(AREA/'input-equivalence.json',dict(program=ref(SELF),registration=reg,candidate=new['candidate'],historical_1p5_candidate=old['candidate'],
        target_035_official_weight=small,research_weight=old['research_model_sha256'],tokenizer_observations=ref(rawfile),unique_prompts=len(vectors),
        groups=groups,keys=by_key,new_035_1p5_native_inference_count=0,scope='Equal projected IDs and controls identify reusable historical input facts only. The 033 historical 1.5B decision and EOS belong to its original run. Computing tokenizer vectors neither executes the 035 1.5B host nor supplies a 035 decision or stop receipt.'))


if __name__=='__main__':print(verify())
