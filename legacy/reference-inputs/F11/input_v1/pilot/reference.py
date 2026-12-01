"""Small offline reference demonstration: not an LLM, production PEP, or Fabric adapter."""
from pathlib import Path
from contextlib import closing
import sqlite3, json, hashlib, datetime, platform
from fixture import make_db
P=Path(__file__).parent
PARAMS={'m1':'2026-10','m2':'2026-11','cutoff':20}
REQUIRED={'metric','scope','watermark','grain','join','source_auth','evidence'}
def gate(hard,soft=(),permission='permit',depends=None):
    bad=[k for k,v in hard.items() if v!='satisfied']
    if depends:
        visiting=set(); done=set()
        def visit(n):
            if n in visiting: return False
            if n in done: return True
            visiting.add(n)
            for m in depends.get(n,[]):
                if not visit(m):return False
            visiting.remove(n);done.add(n);return True
        if not all(visit(k) for k in depends):bad.append('dependency_cycle')
        for k,ds in depends.items():
            if hard.get(k)=='satisfied' and any(hard.get(d)!='satisfied' for d in ds):bad.append(k+':dependency')
    if permission!='permit':bad.append('authorization')
    return {'decision':'Blocked' if bad else 'Conditional' if soft else 'Ready','blocking':sorted(set(bad)),'soft_gaps':list(soft),'coverage':sum(v=='satisfied' for v in hard.values())/len(hard) if hard else None}

def audit_data(db):
    # All probes are fixed statements over synthetic data; not general SQL safety checking.
    q=lambda sql:db.execute(sql).fetchone()[0]
    return {
      'raw_work_rows':q('select count(*) from work_fact'),
      'raw_time_rows':q('select count(*) from time_fact'),
      'direct_fact_join_rows':q("select count(*) from work_fact w join time_fact t on w.employee_id=t.employee_id and w.work_date=t.work_date where w.work_mode='production' and t.work_mode='production'"),
      'production_work_rows':q("select count(*) from work_fact where work_mode='production'"),
      'production_daily_grains':q("select count(*) from (select employee_id,work_date from work_fact where work_mode='production' group by employee_id,work_date)"),
      'ambiguous_dimension_keys_naive':q('select count(*) from (select employee_id from employee_dim group by employee_id having count(*)>1)'),
      'temporal_mapping_violations':q("select count(*) from (select w.employee_id,w.work_date from (select distinct employee_id,work_date from work_fact where work_mode='production') w left join employee_dim d on w.employee_id=d.employee_id and w.work_date>=d.valid_from and w.work_date<d.valid_until group by w.employee_id,w.work_date having count(d.employee_id)<>1)"),
      'unmatched_daily_grains':q("with w as(select distinct employee_id,work_date from work_fact where work_mode='production'),t as(select distinct employee_id,work_date from time_fact where work_mode='production') select (select count(*) from (select * from w except select * from t))+(select count(*) from (select * from t except select * from w))"),
      'null_or_negative':q("select (select count(*) from work_fact where employee_id is null or work_date is null or work_mode is null or units is null or units<0)+(select count(*) from time_fact where employee_id is null or work_date is null or work_mode is null or hours is null or hours<0)"),
      'zero_daily_hours':q("select count(*) from (select employee_id,work_date from time_fact where work_mode='production' group by employee_id,work_date having sum(hours)<=0)"),
      'independent_totals':[dict(r) for r in db.execute("select substr(work_date,1,7) month,sum(units) units,(select sum(hours) from time_fact t where t.work_mode='production' and substr(t.work_date,1,7)=substr(w.work_date,1,7)) hours from work_fact w where work_mode='production' group by substr(work_date,1,7) order by month")]
    }

def query(db,permission='permit'):
    if permission!='permit':raise PermissionError('DENIED')
    # Query is read-only and fixed, not user-controlled. SQLite query_only is an additional local guard.
    db.execute('PRAGMA query_only=ON')
    return [dict(r) for r in db.execute((P/'query_sqlite.sql').read_text(),PARAMS)]

def reconcile(rows,audit):
    sums={}
    for r in rows:
        s=sums.setdefault(r['month'],[0,0]);s[0]+=r['units'];s[1]+=r['hours']
    independent={r['month']:[r['units'],r['hours']] for r in audit['independent_totals']}
    return sums==independent and not any(audit[x] for x in ['temporal_mapping_violations','unmatched_daily_grains','null_or_negative','zero_daily_hours'])

def decompose(rows):
    b={r['team']:r for r in rows if r['month']==PARAMS['m1']}; c={r['team']:r for r in rows if r['month']==PARAMS['m2']}
    assert b.keys()==c.keys()
    h0=sum(r['hours'] for r in b.values());h1=sum(r['hours'] for r in c.values())
    p0=sum(r['units'] for r in b.values())/h0;p1=sum(r['units'] for r in c.values())/h1
    within=sum(c[k]['hours']/h1*(c[k]['productivity']-b[k]['productivity']) for k in b)
    mix=sum((c[k]['hours']/h1-b[k]['hours']/h0)*b[k]['productivity'] for k in b)
    assert abs((p1-p0)-(within+mix))<1e-9
    return {'baseline':p0,'current':p1,'absolute_change':p1-p0,'relative_change':(p1-p0)/p0,'within_team_component':within,'mix_component':mix,'causal_conclusion':False}

def knowledge_transition(state,target,verified=False,approval=False,publisher=False):
    ok={('raw','candidate'),('candidate','verified'),('verified','accepted'),('accepted','active'),('active','superseded'),('active','revoked')}
    if (state,target) not in ok:raise ValueError('INVALID_TRANSITION')
    if target=='verified' and not verified:raise ValueError('EVIDENCE_REQUIRED')
    if target=='accepted' and not approval:raise PermissionError('APPROVAL_REQUIRED')
    if target in ('active','superseded','revoked') and not (approval and publisher):raise PermissionError('PUBLISHER_REQUIRED')
    return target

def run():
    with closing(make_db()) as db:
        audit=audit_data(db)
        hard={k:'satisfied' for k in REQUIRED};hard['metric']='conflict';hard['join']='unknown'
        g1=gate(hard)
        hard['metric']='satisfied' # fixture-authorized v2, old SSRS behavior remains evidence of discrepancy
        # Probe resolves grain and temporal SCD join, not causal evidence.
        hard['join']='satisfied' if audit['temporal_mapping_violations']==0 and audit['unmatched_daily_grains']==0 else 'invalid'
        g2=gate(hard)
        if g2['decision']!='Ready':raise RuntimeError(g2)
        rows=query(db); ok=reconcile(rows,audit); decomposition=decompose(rows)
        assert ok
        g3=gate({'result_reconciliation':'satisfied' if ok else 'invalid'},['causal_mechanism_unproven'])
        out={'evidence_class':'EXP_LOCAL_SYNTHETIC','scope':'SQLite fixed fixture; simulated task steps, no LLM calls or real enterprise source/permissions','python':platform.python_version(),'sqlite':sqlite3.sqlite_version,'recorded_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'fixture_sha256':hashlib.sha256((P/'fixture.py').read_bytes()).hexdigest(),'sql_sha256':hashlib.sha256((P/'query_sqlite.sql').read_bytes()).hexdigest(),'gate_initial':g1,'probes':audit,'gate_query':g2,'query_rows':rows,'reconciled':ok,'decomposition':decomposition,'gate_final':g3,'model_calls':[],'knowledge':'candidate_only'}
        return out
if __name__=='__main__':
    out=run(); (P/'actual_run.json').write_text(json.dumps(out,ensure_ascii=False,indent=2));print(json.dumps(out,ensure_ascii=False,indent=2))
