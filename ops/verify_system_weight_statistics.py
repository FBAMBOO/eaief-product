"""Independent semantic and paired statistical calculations for the 024 weight-size holdout."""
from collections import Counter
import math,re
import numpy as np


def resolve(q):
    """Re-derive the gold from the published facts after model predictions have been sealed."""
    text=q['record'];question=q['question'];options=q['options'];group=q['stratum']
    if group=='queue':
        tuples=re.findall(r'([A-Z][A-Za-z]+): due (\d+), arrival (\d+)',text)
        assert len(tuples)==3
        return min(tuples,key=lambda v:(int(v[1]),int(v[2])))[0]
    if group=='inventory':
        values=list(map(int,re.findall(r'\b\d+\b',text)));assert len(values)==4
        stock,held,spoiled,_=values
        if 'unspoiled' in question:n=stock-spoiled
        elif 'unavailable' in question:n=held+spoiled
        elif 'available' in question:n=stock-held-spoiled
        else:raise ValueError(question)
        return f'{n} crates'
    if group=='delivery':
        requested=int(re.search(r'The request is [A-Z\d-]+, issue (\d+)\.',text).group(1))
        if 'no acknowledgement' in text:return 'Record arrival as unconfirmed'
        acknowledged=int(re.search(r'issue (\d+)\.$',text).group(1))
        return 'Acknowledge the requested issue' if acknowledged==requested else 'File the acknowledgement under an earlier issue'
    assert group=='effective_date'
    matches=re.findall(r'the ([A-Za-z]+ team) (?:until|from) day (\d+)',text)
    assert len(matches)==3 and int(matches[0][1])+1==int(matches[1][1])<int(matches[2][1])
    day=int(re.search(r'day (\d+)\?',question).group(1))
    return matches[0][0] if day<int(matches[1][1]) else matches[1][0] if day<int(matches[2][1]) else matches[2][0]


def summarize(panel,gold,predictions):
    groups={};details=[];used=Counter()
    for item in sorted(panel,key=lambda q:q['id']):
        t=item['id'];s=item['stratum'];g=gold[t]
        assert g['stratum']==s and resolve(item)==g['answer']==item['options']['ABC'.index(g['letter'])]
        used[s,g['letter']]+=1
        pair={arm:predictions[t,arm]==g['letter'] for arm in ('small','large')}
        groups.setdefault(s,[]).append([int(pair['small']),int(pair['large'])])
        details.append(dict(id=t,stratum=s,gold=g['letter'],predictions={arm:predictions[t,arm] for arm in pair},correct=pair))
    assert len(used)==12 and set(used.values())=={2} and len(groups)==4 and all(len(x)==6 for x in groups.values())
    rng=np.random.default_rng(9246);draws=np.zeros(10000);per={}
    for name,arr in sorted(groups.items()):
        values=np.asarray(arr,dtype=int);diff=values[:,1]-values[:,0]
        draws+=rng.choice(diff,size=(10000,6),replace=True).sum(axis=1)
        per[name]=dict(small_correct=int(values[:,0].sum()),large_correct=int(values[:,1].sum()),paired_difference=float(diff.mean()),n=6)
    ci=np.quantile(draws/24,[.025,.975],method='linear').tolist()
    totals={arm:sum(g[arm+'_correct'] for g in per.values()) for arm in ('small','large')}
    return dict(totals=totals,strata=per,paired_delta=(totals['large']-totals['small'])/24,paired_ci95=ci,per_stratum_no_worse=all(x['paired_difference']>=0 for x in per.values()),strict_positive_lower=ci[0]>0,items=details)
