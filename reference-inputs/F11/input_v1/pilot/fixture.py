"""Synthetic, deterministic EAIEF business fixture. Not real corporate data."""
import sqlite3
from pathlib import Path

def make_db():
    db=sqlite3.connect(':memory:')
    db.row_factory=sqlite3.Row
    db.executescript('''
    create table work_fact(work_id text primary key,employee_id text,work_date text,work_mode text,units integer);
    create table time_fact(time_id text primary key,employee_id text,work_date text,work_mode text,hours real);
    create table employee_dim(employee_id text,team text,valid_from text,valid_until text,primary key(employee_id,valid_from));
    create table action_queue(id text primary key, version integer, status text);
    insert into employee_dim values ('e1','OLD','2025-01-01','2026-10-01'),('e1','A','2026-10-01','9999-12-31'),('e2','B','2025-01-01','9999-12-31');
    insert into action_queue values('case-1',1,'open');
    ''')
    for month in ('2026-10','2026-11'):
        for day in range(1,21):
            for emp in ('e1','e2'):
                if month=='2026-10': u,h=(40,5) if emp=='e1' else (20,5)
                else: u,h=(17+day%2,2+day%2) if emp=='e1' else (22+day%2,7+day%2)
                date=f'{month}-{day:02d}'; base=f'{date}:{emp}'
                # Two fact rows per day, independently aggregated; direct fact join is a fan-out.
                db.executemany('insert into work_fact values(?,?,?,?,?)',[(base+':w1',emp,date,'production',u//2),(base+':w2',emp,date,'production',u-u//2)])
                db.executemany('insert into time_fact values(?,?,?,?,?)',[(base+':t1',emp,date,'production',h/2),(base+':t2',emp,date,'production',h/2)])
            db.execute('insert into work_fact values(?,?,?,?,?)',(date+':trainw','e1',date,'training',2))
            db.execute('insert into time_fact values(?,?,?,?,?)',(date+':traint','e1',date,'training',1))
    db.commit();return db
