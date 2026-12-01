-- DES: exactly one temporal dimension row and counterpart time grain per work grain.
with w as (select distinct employee_id,work_date from {{ source('approved','work_fact') }} where work_mode='production'),
t as (select distinct employee_id,work_date from {{ source('approved','time_fact') }} where work_mode='production')
select w.employee_id,w.work_date from w
left join t on w.employee_id=t.employee_id and w.work_date=t.work_date
left join {{ source('approved','employee_dim') }} d on w.employee_id=d.employee_id and w.work_date>=d.valid_from and w.work_date<d.valid_until
group by w.employee_id,w.work_date having count(d.employee_id)<>1 or count(t.employee_id)<>1
union all
select t.employee_id,t.work_date from t left join w on t.employee_id=w.employee_id and t.work_date=w.work_date where w.employee_id is null
