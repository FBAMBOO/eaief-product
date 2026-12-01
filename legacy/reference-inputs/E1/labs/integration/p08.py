"""Matched-window synthetic validation on two actual embedded engines."""
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date
import json
import math
import random
import sqlite3
import statistics
import sys
import tempfile
from pathlib import Path
from time import perf_counter_ns

import duckdb
import sqlglot

from common import Recorder, arguments, digest, elapsed, save

TABLES = {
    'work_fact': 'work_id varchar, employee_id varchar, work_date varchar, work_mode varchar, units integer',
    'time_fact': 'time_id varchar, employee_id varchar, work_date varchar, work_mode varchar, hours double',
    'employee_dim': 'employee_id varchar, team varchar, valid_from varchar, valid_until varchar',
}


@dataclass(frozen=True)
class Request:
    metric: str = 'productivity.v2'
    role: str = 'sim-a-reader'
    environment: str = 'SIM-A'
    cutoff: int = 20
    months: tuple = ('2026-10', '2026-11')


def permitted(r):
    return (r.role in ('sim-a-reader', 'sim-a-validator') and r.environment == 'SIM-A' and
            r.metric == 'productivity.v2' and type(r.cutoff) is int and 1 <= r.cutoff <= 20 and
            r.months == ('2026-10', '2026-11'))


def compile_sql(text, engine, compiler):
    # Only the signed, pinned template is eligible input; values stay bound.
    if compiler == 'ast':
        tree = sqlglot.parse_one(text, read='sqlite')
        text = tree.sql(dialect=engine, unsupported_level=sqlglot.ErrorLevel.RAISE)
    if engine == 'duckdb':
        text = text.replace('SUM(hours) hours','SUM(hours) AS hours').replace('SUM(t.hours) hours','SUM(t.hours) AS hours').replace('1,7) month','1,7) AS month')
        for name in ('m1', 'm2', 'cutoff'):
            text = text.replace(':' + name, '$' + name)
    return text


def data(f1):
    sys.path.insert(0, str(f1 / 'input_v1/pilot'))
    from fixture import make_db
    with closing(make_db()) as conn:
        return {name: [tuple(r) for r in conn.execute('select * from ' + name)] for name in TABLES}


def copy_data(d):
    return {name: list(rows) for name, rows in d.items()}


def oracle(d, cutoff):
    """Python employee-day aggregation and exact dimension cardinality; no SQL."""
    daily = []
    for table in ('work_fact', 'time_fact'):
        totals = defaultdict(float)
        seen = set()
        for identifier, emp, day, mode, value in d[table]:
            if identifier is None:
                raise ValueError('null_source_key')
            if type(day) is not str or date.fromisoformat(day).isoformat() != day:
                raise ValueError('noncanonical_day')
            if identifier in seen:
                raise ValueError('duplicate_source_key')
            seen.add(identifier)
            if None in (emp, day, mode, value) or value < 0:
                raise ValueError('invalid_fact')
            if mode == 'production' and day[:7] in ('2026-10','2026-11') and int(day[-2:]) <= cutoff:
                totals[(emp, day)] += value
        daily.append(totals)
    work, time = daily
    if work.keys() != time.keys():
        raise ValueError('grain_mismatch')
    totals = defaultdict(lambda: [0.0, 0.0])
    for (emp, day), units in work.items():
        hours = time[(emp, day)]
        if hours <= 0:
            raise ValueError('zero_denominator')
        teams = [team for who,team,start,end in d['employee_dim'] if who == emp and start <= day < end]
        if len(teams) != 1 or not teams[0]:
            raise ValueError('temporal_mapping')
        v = totals[(day[:7],teams[0])]
        v[0] += units
        v[1] += hours
    return [[m, t, u, h, u/h] for (m,t),(u,h) in sorted(totals.items())]


def guard(conn, cutoff=20):
    # Identity and Gregorian input integrity are checked at source intake over this SIM batch.
    # Business cardinality, denominators and mappings apply to the matched report window.
    for tab,key in (('work_fact','work_id'),('time_fact','time_id')):
        for identifier, day in conn.execute(f'select {key},work_date from {tab}').fetchall():
            if identifier is None: raise ValueError('null_source_key')
            if type(day) is not str or date.fromisoformat(day).isoformat()!=day:
                raise ValueError('noncanonical_day')
    checks = {
        'duplicate_source_key': """select 1 from work_fact group by work_id having count(*) > 1 union all
                                   select 1 from time_fact group by time_id having count(*) > 1""",
        'invalid_fact': """select 1 from work_fact where employee_id is null or work_date is null or work_mode is null or units is null or units < 0
                           union all select 1 from time_fact where employee_id is null or work_date is null or work_mode is null or hours is null or hours < 0""",
        'grain_mismatch': """with w as (select distinct employee_id,work_date from work_fact where work_mode='production'), t as
                             (select distinct employee_id,work_date from time_fact where work_mode='production')
                             select * from (select * from w except select * from t) x union all select * from (select * from t except select * from w) y""",
        'zero_denominator': """select 1 from time_fact where work_mode='production' group by employee_id,work_date having sum(hours)<=0""",
        'temporal_mapping': """with w as (select distinct employee_id,work_date from work_fact where work_mode='production')
                              select 1 from w left join employee_dim d on w.employee_id=d.employee_id and w.work_date>=d.valid_from and w.work_date<d.valid_until
                              group by w.employee_id,w.work_date having count(d.team)<>1""",
    }
    for label, stmt in checks.items():
        params=()
        if label in ('grain_mismatch','zero_denominator','temporal_mapping'):
            term="(substr(work_date,1,7) in ('2026-10','2026-11') and cast(substr(work_date,9,2) as integer)<=?)"
            stmt=stmt.replace("work_mode='production'", "work_mode='production' and "+term)
            params=tuple([cutoff]*stmt.count('?'))
        if conn.execute(stmt, params).fetchone():
            raise ValueError(label)


def execute_plan(conn, request, source_sql, engine, compiler):
    if not permitted(request): raise PermissionError('plan outside grant')
    guard(conn,request.cutoff)
    stmt=compile_sql(source_sql,engine,compiler)
    return list(map(list,conn.execute(stmt,{'m1':request.months[0],'m2':request.months[1],'cutoff':request.cutoff}).fetchall()))


def database(path, engine, d):
    con = sqlite3.connect(path) if engine=='sqlite' else duckdb.connect(str(path))
    with closing(con):
        for tb, columns in TABLES.items():
            con.execute(f'create table {tb}({columns})')
            con.executemany(f'insert into {tb} values ({",".join("?" for _ in d[tb][0])})', d[tb])
        con.commit()
    if engine=='sqlite':
        return sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    return duckdb.connect(str(path), read_only=True, config={'enable_external_access': 'false'})


def scenario(d, name):
    d = copy_data(d)
    w,t,dim = (d[k] for k in TABLES)
    if name=='duplicate': w.append(w[0])
    if name=='scd': dim.append(('e1','X','2026-10-10','2026-11-15'))
    if name=='null': t[0] = (*t[0][:-1], None)
    if name=='missing': t[:] = [r for r in t if r[1:4] != ('e1','2026-10-01','production')]
    if name=='zero': t[:] = [(*r[:-1],0) if r[1:4] == ('e1','2026-10-01','production') else r for r in t]
    if name=='day21':
        w.append(('w-21','e1','2026-11-21','production',250))
        t.append(('t-21','e1','2026-11-21','production',5.0))
    if name=='late': w.append(('w-late','e2','2026-11-15','production',17))
    return d


def main():
    args=arguments()
    rec=Recorder(args.out)
    base=data(args.f1)
    pilot=args.f1/'input_v1/pilot'
    text=(pilot/'query_sqlite.sql').read_text(encoding='utf-8')
    frozen=json.loads((pilot/'actual_run.json').read_bytes())['query_rows']
    rec.check('independent_python_vs_signed_gold', [list(r.values()) for r in frozen], oracle(base,20))
    stats=defaultdict(list)
    sqlfiles={}
    with tempfile.TemporaryDirectory() as td:
        for engine in ('sqlite','duckdb'):
            for name in ('clean','late','day21','duplicate','scd','null','missing','zero'):
                d=scenario(base,name)
                with closing(database(Path(td)/f'{engine}-{name}.db', engine, d)) as conn:
                    try: expected=oracle(d,20)
                    except ValueError as exc: expected=str(exc)
                    for compiler in ('template','ast'):
                        sql=compile_sql(text,engine,compiler)
                        sqlfiles[engine+'-'+compiler]=sql
                        if name=='clean':
                            candidates=['template','ast']*30
                            random.Random(2608).shuffle(candidates)
                            if compiler=='template':
                                for i, variant in enumerate(candidates):
                                    start=perf_counter_ns()
                                    rows=execute_plan(conn,Request(),text,engine,variant)
                                    ms=elapsed(start)
                                    rec.check('paired_workload',expected,list(map(list,rows)),engine=engine,compiler=variant,round=i,ms=ms)
                                    stats[engine+'-'+variant].append(ms)
                        try:
                            actual=execute_plan(conn,Request(),text,engine,compiler)
                        except ValueError as exc: actual=str(exc)
                        rec.check(name,expected,actual,engine=engine,compiler=compiler)
                        if name=='clean':
                            swapped=[row.copy() for row in actual]
                            swapped[0][2:],swapped[1][2:]=swapped[1][2:],swapped[0][2:]
                            rec.check('equal_month_totals_wrong_team',False,swapped==expected,engine=engine,compiler=compiler,observed=swapped)
                    if name=='clean':
                        try: conn.execute('create table sim_schema_probe(dummy integer)')
                        except (sqlite3.OperationalError,duckdb.Error) as exc: denied=type(exc).__name__
                        else: denied=None
                        rec.check('source_readonly',True,denied is not None,engine=engine,error=denied)
        r=Request()
        for label,update,allow in [('reader',{},True),('validator',{'role':'sim-a-validator'},True),('other tenant',{'role':'sim-b-reader'},False),
              ('environment',{'environment':'SIM-B'},False),('day range',{'cutoff':21},False),
              *[(x,{'metric':x},False) for x in ('ad_hoc_ddl','ad_hoc_dml','unlisted_function','multiple_statements')]]:
            with closing(database(Path(td)/f'grant-{label}.db','sqlite',base)) as conn:
                dispatched=[]
                conn.set_trace_callback(dispatched.append)
                try: execute_plan(conn,replace(r,**update),text,'sqlite','template')
                except PermissionError: dispatched_ok=False
                else: dispatched_ok=True
                rec.check(label,allow,dispatched_ok,statements=len(dispatched))
                if not allow: rec.check('denied_read_count_'+label,0,len(dispatched))
    save(args.out/'sql.json',sqlfiles)
    save(args.out/'metrics.json',{k:{'n':len(v),'p50_ms':statistics.median(v),'p95_ms':sorted(v)[math.ceil(.95*len(v))-1]} for k,v in stats.items()})
    save(args.out/'manifest.json',{'source':{n:digest((pilot/n).read_bytes()) for n in ('query_sqlite.sql','fixture.py','actual_run.json')},'params':{'m1':'2026-10','m2':'2026-11','cutoff':20},'seed':2608,'fabric_visibility':'unknown','timezone':'fixture day literal; enterprise calendar unknown'})
    rec.finish()


if __name__=='__main__':
    main()

