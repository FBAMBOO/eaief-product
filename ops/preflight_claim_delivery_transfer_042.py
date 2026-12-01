"""Check the released product's caller/receiver boundary without a model generation or oracle access."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_claim_delivery_transfer_042 import BASE,PANEL,engine,bind_host
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def worker(home):
    subj=read(BASE/'subject.json');handoff=read(checked(subj['handoff']));assert handoff['candidate']==subj['archive']
    for name,pin in subj['members'].items():assert sha256((home/name).read_bytes()).hexdigest()==pin
    def guard(event,args):
        if event=='open' and isinstance(args[0],str) and (Path(args[0]).resolve().is_relative_to(PANEL) or 'independent-oracles' in Path(args[0]).parts):raise PermissionError('Oracle unavailable')
    sys.addaudithook(guard);sys.path[:0]=[str(home/'src'),str(home/'tests/context')]
    from eaief.context import ContextService
    from eaief.context.choices import fit_choice_prompt
    from context_fixture import authority
    profile=read(checked(subj['descriptor']));weight=Path(read(checked(profile['source']))['cached']);model=bind_host(home)(home/'.runtime/verified',engine.TEMP/'e3q11-llama',weight)
    questions=read(home/'public.json');rows=[]
    for q in questions:
        for mode in ('fixed','free'):
            for arm in ('D_full','baseline'):
                source=(q['record'][:640] if mode=='fixed' else q['record']) if arm=='D_full' else 'No retrieved records.'
                d=dict(kind='value',text=source,unit='record',scope=q['id'],root='snapshot/'+q['id'],valid_from=1,valid_until=40,known=1)
                encoded=json.dumps(d,ensure_ascii=False,separators=(',',':'),sort_keys=True)
                for i,opts in enumerate(q['orders']):
                    prompt,layout=fit_choice_prompt(q['question'],[encoded],opts,model.tokenize,1022)
                    n=len(model.tokenize(prompt));assert n+2<=1024
                    rows.append(dict(id=q['id'],mode=mode,arm=arm,seed=42+i,source_sha256=sha256(source.encode()).hexdigest(),
                        prompt_sha256=sha256(prompt.encode()).hexdigest(),prompt_tokens=n,layout=layout['layout']))
    fixtures=[('matching','A','verified','A'),('contradiction','B','pending_verification',None),
              ('absent','A','pending_verification','C'),('absent_without_fallback','A','pending_verification',None)]
    options=['Local vote for one.','Local vote for two.','Local vote for more information.'];examples=[];source_root='snapshot/commissioning'
    question='Use the final observation for items SP-112 and SP-227. Record a disposition for the two named items.'
    outcomes={options[0]:'one',options[1]:'two'};cases=[]
    for key,letter,status,want in fixtures:
        pair=['SP-112','SP-227'] if key in ('matching','contradiction') else ['SP-112','SP-932']
        text='final observation '+json.dumps(dict(parts=pair,finding='one',status='verified'))+'\nFiled in the commissioning register.'
        cases.append(dict(case=key,question=question,unit='choice',options=list('ABC'),req=dict(tenant='A',scope=key,epoch=4,as_of=18,required=['value']),
                          snap=dict(items=[dict(kind='value',text=text,unit='record',scope=key,root=source_root,approved=True,tenant='A',known=1,valid_from=1,valid_until=40)])))
    with TemporaryDirectory(prefix='eaief-dual-preflight-',ignore_cleanup_errors=True) as d:
        local=Path(d).resolve()
        with authority(home/'.runtime/verified',engine.TEMP/'eaief-dev-51fad9a6/core-pg/pgsql/bin',local,cases) as env:
            svc=ContextService(env['catalog'],env['gate'],local/'contexts.sqlite',model.tokenize,env['resolve_credential'])
            for key,letter,status,want in fixtures:
                rule=dict(pending_option=options[2] if key!='absent_without_fallback' else None,claims=[dict(subjects=['SP-112','SP-227'],ordered=False,record_label='final observation',
                          endpoint_fields=['parts'],finding_field='finding',outcomes=outcomes,source_roots=[source_root])]);original=dict(content=letter,note='fixed commissioning response')
                env['grant'](key,2,dict(choice_options=options,prompt_suffix='',claim_evidence=rule,model_options=dict(seed=42,temperature=0,grammar='root ::= [ABC]',stop=['\n'])))
                env['handler'][0]=lambda *_,answer=original:answer
                handle=svc.prepare(key,question,'full');packet=svc.reopen(handle);reply=svc.deliver(handle)
                raw_sha=sha256(json.dumps(original).encode()).hexdigest(); assert reply['native_response_sha256']==raw_sha
                assert reply['claim_verification']['status']==status and reply['response']['content']==want
                env['grant'](key,3,dict(allow=False));before=len(env['receiver'])
                try:svc.deliver(handle)
                except PermissionError:pass
                else:raise AssertionError('withdrawn grant still reached receiver')
                assert len(env['receiver'])==before
                examples.append(dict(case=key,submitted_raw=letter,returned=reply['response'],reason=reply['claim_verification']['reason'],source=packet['documents'][0]['evidence_ref'],
                                     verdict_witnesses=reply['claim_verification']['witnesses'],raw_socket_sha256=raw_sha,withdrawal_denied=True))
    return immutable(BASE/'physical-preflight.json',dict(program=ref(Path(__file__).resolve()),object=ref(BASE/'subject.json'),inputs=rows,n=len(rows),
        max_submitted_tokens=max(x['prompt_tokens'] for x in rows),native_model_generations=0,four_control_calls=examples,
        scope='True product, real scoped source and ordinary local HTTP boundary with explicitly predetermined commissioning responses only; all public token budgets checked via the shipped renderer and native vocabulary. This receipt is not the native model study.'))


def run():
    obj=read(BASE/'subject.json');c=read(checked(obj['commitment']));
    with TemporaryDirectory(prefix='eaief-preflight-release-',ignore_cleanup_errors=True) as t:
        home=Path(t).resolve();engine.candidate_env.CANDIDATE=checked(obj['archive']);engine.candidate_env.stage(home,'trial');shutil.copyfile(checked(c['public']),home/'public.json')
        subprocess.run([engine.SERVICE,'-I','-B','-X','utf8',Path(__file__).resolve(),'worker',home],cwd=engine.TEMP,check=True)


if __name__=='__main__':print(worker(Path(sys.argv[2]).resolve())) if sys.argv[1:2]==['worker'] else run()
