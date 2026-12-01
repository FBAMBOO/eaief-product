"""Check permitted fields, aligned option rotations and both real tokenizer budgets without classifying a case."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

SELF=Path(__file__).resolve()
sys.path.insert(0,str(SELF.parent))
from run_claim_format_transfer_044 import AREA,PANEL,bind_host,design,engine,packets
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def worker(home):
    registration=design();plan=read(checked(registration));commit,q=packets();old=read(checked(plan['original_order_public']))
    assert len(q)==len(old)==24 and [{k:v for k,v in d.items() if k!='orders'} for d in q]==[{k:v for k,v in d.items() if k!='orders'} for d in old]
    before=Counter(t['source_root'] for t in q);orders={root:{tuple(tuple(v) for v in u['orders']) for u in q if u['source_root']==root} for root in before}
    assert list(before.values())==[4]*6 and all(len(x)==1 for x in orders.values());assert len({next(iter(x))[0] for x in orders.values()})==6
    def lock(event,args):
        if event=='open' and isinstance(args[0],str):
            p=Path(args[0]).resolve()
            if 'independent-oracles' in p.parts or p.parent==PANEL and p.name in ('opened.json','oracle.bin','release.json'):raise PermissionError('No answer or protected key in budget check')
    sys.addaudithook(lock);d=read(checked(commit['descriptor']));w=Path(read(checked(d['source']))['cached']);sys.path.insert(0,str(home/'src'))
    from eaief.context.choices import fit_choice_prompt
    tokenizer=bind_host(home)(home/'.runtime/verified',engine.TEMP/'e3q11-llama',w).tokenize
    counts=Counter();rows=[]
    for packet in q:
        for mode in ('fixed','free'):
            txt=packet['record'][:640] if mode=='fixed' else packet['record']
            for arm in ('D_full','baseline'):
                material=txt if arm=='D_full' else 'No retrieved records.'
                rec=dict(kind='value',unit='record',text=material,root=packet['source_root'],scope=packet['id'],valid_from=1,valid_until=40,known=1)
                data=json.dumps(rec,sort_keys=True,ensure_ascii=False,separators=(',',':'))
                for index,opts in enumerate(packet['orders']):
                    prompt,layout=fit_choice_prompt(packet['question'],[data],opts,tokenizer,1022);tokens=tokenizer(prompt)
                    assert len(tokens)+2<=1024
                    counts[mode+'/'+arm]+=1
                    rows.append(dict(id=packet['id'],mode=mode,arm=arm,seed=42+index,token_count=len(tokens),
                        prompt_sha256=sha256(prompt.encode()).hexdigest(),source_text_sha256=sha256(material.encode()).hexdigest(),layout=layout['layout']))
    assert len(rows)==288 and set(counts.values())=={72}
    return immutable(AREA/'public-input-review.json',dict(program=ref(SELF),protocol=registration,anchor_archive=d['candidate'],tokenizer_weight=d['assets']['weights'],
        counts=counts,original_and_aligned_material_identical=True,four_rows_share_three_full_orders_per_family=True,six_distinct_family_initial_orders=True,
        max_input_tokens=max(r['token_count'] for r in rows),input_plus_output_cap=1024,physical_model_inferences=0,opened_or_scored_cases=0,items=rows))


def run():
    c,_=packets();d=read(checked(c['descriptor']))
    with TemporaryDirectory(prefix='eaief-format-044-budget-',ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();engine.candidate_env.CANDIDATE=checked(d['candidate']);engine.candidate_env.stage(home,'trial')
        subprocess.run([engine.SERVICE,'-I','-B','-X','utf8',SELF,'worker',home],cwd=engine.TEMP,check=True)


if __name__=='__main__':
    if sys.argv[1:2]==['worker']:print(worker(Path(sys.argv[2]).resolve()))
    else:run()
