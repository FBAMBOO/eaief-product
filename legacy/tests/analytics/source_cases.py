"""Provision isolated physical data sources and query the alternate UNION-of-facts oracle."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sys


def main(inputs,out,dialect):
    sys.path.insert(0,str(inputs/"E1/labs/integration"))
    import p08
    base=p08.data(inputs/"F11")
    results={}
    out.mkdir(parents=True,exist_ok=False)
    for name in ("clean","late","relabeled","valid_scd","null","missing","duplicate","scd","zero"):
        source=p08.scenario(base,name)
        if name=="relabeled":
            source["employee_dim"]=[(emp,{"A":"B","B":"A"}.get(team,team),start,end) for emp,team,start,end in source["employee_dim"]]
        if name=="valid_scd":
            source["employee_dim"]=[(emp,team,start,"2026-11-10" if emp=="e2" else end)
                                     for emp,team,start,end in source["employee_dim"]]
            source["employee_dim"].append(("e2","A","2026-11-10","9999-12-31"))
        path=out/(name+".db")
        with closing(p08.database(path,dialect,source)) as db:
            native={table:db.execute("SELECT * FROM "+table+" ORDER BY rowid").fetchall() for table in p08.TABLES}
            pin=sha256(json.dumps(native,sort_keys=True,separators=(",",":")).encode()).hexdigest()
            daily=db.execute("""WITH combined(employee_id,day,u,h) AS (
             SELECT employee_id,work_date,units,0.0 FROM work_fact WHERE work_mode='production'
             UNION ALL SELECT employee_id,work_date,0,hours FROM time_fact WHERE work_mode='production')
             SELECT a.employee_id,a.day,d.team,sum(u),sum(h) FROM combined a
             JOIN employee_dim d ON d.employee_id=a.employee_id AND a.day>=d.valid_from AND a.day<d.valid_until
             WHERE substr(a.day,1,7) IN ('2026-10','2026-11') AND substr(a.day,9,2)<='20'
             GROUP BY a.employee_id,a.day,d.team ORDER BY 1,2,3""").fetchall()
        totals={}
        for _,day,team,u,h in daily:
            pair=totals.setdefault((day[:7],team),[0,0])
            pair[0]+=float(u or 0);pair[1]+=float(h or 0)
        groups=[[month,team,u,h,u/h if h else None] for (month,team),(u,h) in sorted(totals.items())]
        results[name]=dict(watermark=pin,daily=[[*r[:3],float(r[3] or 0),float(r[4] or 0)] for r in daily],rows=groups)
    (out/"oracle.json").write_text(json.dumps(results,allow_nan=False),encoding="utf8")


if __name__=="__main__":main(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),sys.argv[3])
