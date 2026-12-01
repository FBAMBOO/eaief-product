"""An alternate relational oracle over per-employee, per-day source keys."""
from contextlib import closing
import json
from pathlib import Path
import sys
import tempfile


def trial(inputs,out):
    sys.path.insert(0,str(inputs/"E1/labs/integration"))
    import p08
    source=p08.data(inputs/"F11")
    template=(inputs/"F11/input_v1/pilot/query_sqlite.sql").read_text("utf8")
    daily="""WITH amounts AS (
      SELECT employee_id,work_date,units AS u,0 AS h FROM work_fact WHERE work_mode='production'
      UNION ALL
      SELECT employee_id,work_date,0,hours FROM time_fact WHERE work_mode='production')
      SELECT a.employee_id,a.work_date,d.team,sum(a.u),sum(a.h)
      FROM amounts a JOIN employee_dim d ON a.employee_id=d.employee_id AND a.work_date>=d.valid_from
      AND a.work_date<d.valid_until WHERE substr(a.work_date,1,7) IN ('2026-10','2026-11')
      AND substr(a.work_date,9,2)<='20' GROUP BY a.employee_id,a.work_date,d.team ORDER BY 1,2,3"""
    base=None
    evidence=[]
    with tempfile.TemporaryDirectory() as td:
        for name in ("clean","late","wrong-group","null","missing","duplicate","scd","zero"):
            snapshot=p08.scenario(source,name)
            if name=="wrong-group":
                snapshot["employee_dim"]=[(e,{"A":"B","B":"A"}.get(t,t),a,b) for e,t,a,b in snapshot["employee_dim"]]
            with closing(p08.database(Path(td)/(name+".db"),"sqlite",snapshot)) as db:
                if name in ("null","missing","duplicate","scd","zero"):
                    try:
                        p08.execute_plan(db,p08.Request(),template,"sqlite","template")
                    except ValueError as e:
                        evidence.append(dict(case=name,rejected=str(e)))
                        continue
                    raise AssertionError(name)
                per_day=db.execute(daily).fetchall()
                assert len(per_day)==len({r[:3] for r in per_day})
                expected={}
                for _,day,team,units,hours in per_day:
                    pair=expected.setdefault((day[:7],team),[0,0]);pair[0]+=units;pair[1]+=hours
                rows=p08.execute_plan(db,p08.Request(),template,"sqlite","template")
                comparison=[[m,t,u,h,u/h] for (m,t),(u,h) in sorted(expected.items())]
                assert comparison==rows
                if name=="clean":base=rows
                if name=="wrong-group":
                    assert rows!=base and sum(r[2] for r in rows)==sum(r[2] for r in base)
                evidence.append(dict(case=name,keys=per_day,rows=rows,keyed_differences=0))
    out.write_text(json.dumps(evidence,indent=2),encoding="utf8")
    print(len(evidence))


if __name__=="__main__":
    trial(*(Path(p).resolve() for p in sys.argv[1:]))
