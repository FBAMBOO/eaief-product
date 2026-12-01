"""Calendar validation and independent keyed reconciliation for isolated reports and analyses."""
import calendar
from datetime import date
from fractions import Fraction
import math


def month_pair(months, cutoff):
    if len(months)!=2 or months[0]>=months[1]:
        raise ValueError("Supply two distinct calendar months in chronological order")
    ends=[]
    for month in months:
        parsed=date.fromisoformat(month+"-01")
        if parsed.strftime("%Y-%m")!=month:
            raise ValueError("Use canonical YYYY-MM months")
        ends.append(calendar.monthrange(parsed.year,parsed.month)[1])
    if not 1<=cutoff<=min(ends):
        raise ValueError("The cutoff day must exist in each selected month")


def independently_group(data,months,cutoff):
    facts=[]
    for table in ("work_fact","time_fact"):
        by_day={}
        ids=set()
        for key,employee,day,mode,value in data[table]:
            if not all(isinstance(x,str) and x for x in (key,employee,day,mode)) or key in ids:
                raise ValueError("Invalid or repeated source key")
            ids.add(key)
            if date.fromisoformat(day).isoformat()!=day or type(value) not in (int,float) or not math.isfinite(value) or value<0:
                raise ValueError("Invalid fact date or quantity")
            if mode=="production" and day[:7] in months and int(day[-2:])<=cutoff:
                grain=(employee,day)
                by_day[grain]=by_day.get(grain,Fraction(0))+Fraction(str(value))
        facts.append(by_day)
    work,time=facts
    if not work or work.keys()!=time.keys():
        raise ValueError("Missing matched employee-day values")
    segments={}
    for employee,team,start,end in data["employee_dim"]:
        if not all(isinstance(x,str) and x for x in (employee,team,start,end)):
            raise ValueError("Invalid effective dimension")
        if date.fromisoformat(start).isoformat()!=start or date.fromisoformat(end).isoformat()!=end or start>=end:
            raise ValueError("Invalid effective interval")
        segments.setdefault(employee,[]).append((start,end,team))
    groups={}
    for (employee,day),units in work.items():
        assignments=[t for start,end,t in segments.get(employee,[]) if start<=day<end]
        hours=time[(employee,day)]
        if len(assignments)!=1 or hours<=0:
            raise ValueError("No unique effective team or positive production denominator")
        row=groups.setdefault((day[:7],assignments[0]),[0,0])
        row[0]+=units
        row[1]+=hours
    return [[m,t,float(u),float(h),float(u/h)] for (m,t),(u,h) in sorted(groups.items())]
