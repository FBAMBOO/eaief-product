-- DES singular test: validate independent monthly totals and detect missing months.
with w as (select year(work_date) y,month(work_date) m,sum(units) units from {{ source('approved','work_fact') }} where work_mode='production' group by year(work_date),month(work_date)),
t as (select year(work_date) y,month(work_date) m,sum(hours) hours from {{ source('approved','time_fact') }} where work_mode='production' group by year(work_date),month(work_date)),
a as (select year(work_date) y,month(work_date) m,sum(units) units,sum(hours) hours from {{ ref('fct_employee_productivity_daily') }} group by year(work_date),month(work_date))
select coalesce(w.y,t.y,a.y) y,coalesce(w.m,t.m,a.m) m
from w full outer join t on w.y=t.y and w.m=t.m
full outer join a on coalesce(w.y,t.y)=a.y and coalesce(w.m,t.m)=a.m
where w.y is null or t.y is null or a.y is null or w.units<>a.units or t.hours<>a.hours
