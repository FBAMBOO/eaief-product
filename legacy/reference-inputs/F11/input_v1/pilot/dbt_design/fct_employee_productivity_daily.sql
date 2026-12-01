-- DES ONLY: adapt source names and Fabric types; run in authorized SIT, not production.
{{ config(materialized='table') }}
with w as (
 select employee_id, work_date, sum(cast(units as decimal(28,6))) units
 from {{ source('approved','work_fact') }} where work_mode='production' group by employee_id,work_date
), t as (
 select employee_id, work_date, sum(cast(hours as decimal(28,6))) hours
 from {{ source('approved','time_fact') }} where work_mode='production' group by employee_id,work_date
)
select w.employee_id,w.work_date,d.team,w.units,t.hours
from w join t on w.employee_id=t.employee_id and w.work_date=t.work_date
join {{ source('approved','employee_dim') }} d on w.employee_id=d.employee_id
 and w.work_date>=d.valid_from and w.work_date<d.valid_until
