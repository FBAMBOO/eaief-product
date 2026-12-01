-- DESIGN ONLY: execute in authorized SIT against approved views, never PROD.
-- Required parameters: @start1, @end1, @start2, @end2 (end-exclusive).
-- Resolve actual database/schema names and data types; no actual enterprise objects assumed.
WITH w AS (
  SELECT employee_id,work_date,SUM(CAST(units AS decimal(28,6))) AS units
  FROM approved.work_fact
  WHERE work_mode='production'
    AND ((work_date>=@start1 AND work_date<@end1) OR (work_date>=@start2 AND work_date<@end2))
  GROUP BY employee_id,work_date
), t AS (
  SELECT employee_id,work_date,SUM(CAST(hours AS decimal(28,6))) AS hours
  FROM approved.time_fact
  WHERE work_mode='production'
    AND ((work_date>=@start1 AND work_date<@end1) OR (work_date>=@start2 AND work_date<@end2))
  GROUP BY employee_id,work_date
)
SELECT YEAR(w.work_date) AS year_number,MONTH(w.work_date) AS month_number,d.team,
       SUM(w.units) AS units,SUM(t.hours) AS hours,
       CAST(SUM(w.units) AS decimal(28,6))/NULLIF(SUM(t.hours),0) AS productivity
FROM w JOIN t ON w.employee_id=t.employee_id AND w.work_date=t.work_date
JOIN approved.employee_dim d ON d.employee_id=w.employee_id
  AND w.work_date>=d.valid_from AND w.work_date<d.valid_until
GROUP BY YEAR(w.work_date),MONTH(w.work_date),d.team;
