"""Audit reference-scale measurements against the actual archived SQLite authorities."""
from collections import Counter
import gzip,json,math,shutil,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import ROOT,OUT,ref,read,checked,connection,save


def verify():
    d=OUT.parent/'release-024/registry-capacity/run-001';end=ref(d/'execution.json');e=read(checked(end));reg=e['registration'];p=read(checked(reg))
    assert p['candidate']==e['candidate']==read(OUT/'installed-reference-024.json')['candidate'] and e['exit']==0
    assert p['registered_at']<=e['started_at']<=e['ended_at'] and p['subjects']==[1000,100000,1000000] and p['concurrency']==[1,10,50]
    for f in e['raw']:checked(f)
    counts=Counter();grid={}
    with tempfile.TemporaryDirectory(prefix='eaief-review-registry-') as temporary:
        for n in p['subjects']:
            archive=d/('objects-%s.sqlite.gz'%n);f=Path(temporary)/(str(n)+'.sqlite')
            with gzip.open(archive,'rb') as r,f.open('xb') as w:shutil.copyfileobj(r,w)
            with connection(f) as db:
                assert db.execute('select count(*),sum(revoked) from ref_record').fetchone()==(n,n//8)
                assert db.execute('select count(*) from ref_reader').fetchone()==(n,)
                assert db.execute('select tenant,count(*) from ref_record group by tenant order by tenant').fetchall()==[('east',n//2),('west',n//2)]
                for workers in p['concurrency']:
                    report=read(d/('objects-%s-workers-%s.json'%(n,workers)))
                    assert report['objects']==n and report['workers']==workers and report['source']==ref(archive)
                    rows=report['rows'];assert {r['sequence'] for r in rows}==set(range(max(50,4*workers))) and len(rows)==max(50,4*workers)
                    latency=[];outcomes=Counter()
                    for r in rows:
                        k=r['key'];tenant=r['tenant'];assert 0<=k<n and tenant==('west' if k%2 else 'east') and r['arrival']<=r['start']<=r['end']
                        result=db.execute("select r.body,r.revoked,g.expires from ref_record r join ref_reader g using(tenant,kind,id,revision) where r.tenant=? and r.id=? and r.kind='source' and r.revision=1 and g.actor='reader'",(tenant,'asset-%07d'%k)).fetchone()
                        body,revoked,grant_until=result;assert grant_until==4102444800 and bool(revoked)==(k%8==0)
                        assert r['outcome']==('REFERENCE_HIDDEN' if revoked else 'returned') and r['body']==(None if revoked else json.loads(body))
                        latency.append((r['end']-r['arrival'])/1e6);outcomes[r['outcome']]+=1
                    p95=sorted(latency)[math.ceil(.95*len(latency))-1];assert math.isclose(p95,report['p95_end_to_end_ms'])
                    grid[f'{n}/{workers}']=dict(n=len(rows),outcomes=dict(outcomes),p95_ms=p95,met=p95<=p['target_p95_queue_plus_read_ms'])
                    counts.update(outcomes)
    assert counts=={'returned':783,'REFERENCE_HIDDEN':117} and len(grid)==9
    nodes={'CHECK-P14':dict(status='PARTIAL',criteria=dict(object_registry=f'9 native lookup cells and 900 requests, {counts["returned"]} authorized exact payloads plus {counts["REFERENCE_HIDDEN"]} pre-withdrawn refusals; every population and read grant rechecked on three native authorities.',capacity='Object counts 1k, 100k and 1m; concurrency 1, 10 and 50. All nine nearest-rank P95 times, including waiting, below 500 ms.',remaining='Named deployments, sustained complete Core workload, off-host failover and support economics remain outside this test.'))}
    return save('registry-scale-024',dict(revision='CR-F2-005',candidate_sha256=read(ROOT/'baseline-revisions/CR-F2-005/manifest.json')['candidate_sha256'],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,cells=grid,run_binding=dict(candidate=p['candidate'],dataset=reg,runner=p['runner'],raw=e['raw'],registered_at=p['registered_at'],started_at=e['started_at'],ended_at=e['ended_at'],window_sources=[reg,end],isolation='Current local TypeRegistry and independent tenant-keyed synthetic SQLite objects and grants.',data_origin='SYNTHETIC')))
if __name__=='__main__':print(verify())
