-- DES singular test: any returned row fails; pre-join matching tests still required.
select employee_id,work_date from {{ ref('fct_employee_productivity_daily') }}
group by employee_id,work_date having count(*)<>1
