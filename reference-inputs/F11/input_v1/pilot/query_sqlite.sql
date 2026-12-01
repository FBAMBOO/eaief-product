-- SIM fixture only. Parameters :m1, :m2, :cutoff; use matched periods.
WITH w AS (
  SELECT employee_id,work_date,SUM(units) units FROM work_fact
  WHERE work_mode='production' AND substr(work_date,1,7) IN (:m1,:m2)
    AND CAST(substr(work_date,9,2) AS INTEGER)<=:cutoff
  GROUP BY employee_id,work_date
), t AS (
  SELECT employee_id,work_date,SUM(hours) hours FROM time_fact
  WHERE work_mode='production' AND substr(work_date,1,7) IN (:m1,:m2)
    AND CAST(substr(work_date,9,2) AS INTEGER)<=:cutoff
  GROUP BY employee_id,work_date
)
SELECT substr(w.work_date,1,7) month,d.team,SUM(w.units) units,SUM(t.hours) hours,
       1.0*SUM(w.units)/NULLIF(SUM(t.hours),0) productivity
FROM w JOIN t ON w.employee_id=t.employee_id AND w.work_date=t.work_date
JOIN employee_dim d ON w.employee_id=d.employee_id AND w.work_date>=d.valid_from AND w.work_date<d.valid_until
GROUP BY substr(w.work_date,1,7),d.team ORDER BY month,d.team;
