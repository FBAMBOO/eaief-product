"""Verify the subscription receiver and publisher journals and the source owner's phase snapshots."""
from collections import Counter
import json
from math import ceil
from pathlib import Path
import sys

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import connection
from verify_system_reuse import OUT, checked, digest, read, ref
from verify_system_root_causes_025 import immutable


def receipts(path):
    with connection(path) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        [(owner,)]=list(db.execute("SELECT recipient FROM inbox_identity"))
        result={}
        for tenant,key,seq,team,recipient,version,image,sha,at,body in db.execute("SELECT * FROM report_delivery"):
            assert recipient==owner and team=="A" and sha==digest(body) and body[:4]==b"PK\x03\x04"
            result[tenant,key,seq]=(recipient,version,image,sha,at)
        return result


def verify():
    base=OUT.parent/"remediation-031"
    area=base/"subscription-withdrawal"
    ends=sorted(path for path in area.glob("attempt-*/end.json") if read(path)["code"]==0)
    assert len(ends)==1
    end=read(ends[0])
    folder=ends[0].parent
    spec=read(checked(end["registration"]))
    assert spec["candidate"]==end["candidate"]==ref(OUT.parent/"release-030/candidate/EAIEF-REF.zip")
    assert spec["registered_at"]<=end["started_at"]<=end["ended_at"]
    checked(spec["driver"])
    for pin in end["raw"]:
        checked(pin)
    phases=spec["phases"]
    assert phases==["v1-granted","v2-withdrawn","v2-restored","v2-retry"]
    keys=spec["subscriptions"]
    assert len(set(keys))==len(keys)==100 and "control" not in keys
    rows=[json.loads(line) for line in (folder/"requests.jsonl").read_bytes().splitlines()]
    assert [(r["phase"],r["subscription"]) for r in rows]==[(phase,key) for phase in phases for key in ["control",*keys]]
    verified=read(folder/"verified.json")
    assert verified["status"]=="pass"
    first_grants=None
    prior={}
    summary={}
    for i,phase in enumerate(phases):
        snapshot=folder/phase
        with connection(snapshot/"policy.sqlite") as policy:
            assert policy.execute("PRAGMA integrity_check").fetchone()==("ok",)
            registered=dict(policy.execute("SELECT role,public_key FROM role_key"))
            assert set(registered)=={"ci","release"} and len(set(registered.values()))==2
            rights=list(policy.execute("SELECT tenant,actor,team,method FROM team_access ORDER BY method"))
            assert len(rights)==3
            tenant=rights[0][0]
            assert rights==[(tenant,"analyst","A",op) for op in ("build","publish","read")]
            grants={r[3]:r for r in policy.execute("SELECT * FROM report_subscription")}
            if first_grants is None:
                first_grants=grants
                assert set(grants)=={"control",*keys}
                for k,r in grants.items():
                    assert r[:3]==(tenant,"analyst","A") and r[4]==("control" if k=="control" else "batch")
                    assert Path(r[5]).resolve()==folder/(r[4]+".sqlite") and r[6]<r[7] and r[8]==2
            assert grants==({"control":first_grants["control"]} if i==1 else first_grants)
        with connection(snapshot/"publisher.sqlite") as db:
            assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
            [(build,manifest)]=list(db.execute("SELECT id,manifest FROM build"))
            assert digest(manifest)==build
            images={ident:(json.loads(raw),digest(body)) for ident,raw,body in db.execute("SELECT id,binding,content FROM image") if ident==digest(raw)}
            changes=list(db.execute("SELECT seq,tenant,team,prior,next,verb,receipt FROM changes ORDER BY seq"))
            assert len(changes)==len(images)==(1 if i==0 else 2)
            active=None
            for seq,who,team,previous,ident,action,receipt in changes:
                version="v"+str(seq)
                assert (who,team,previous,action)==(tenant,"A",active,"deploy")
                active=ident
                envelope=json.loads(receipt)
                req=envelope["approval"]
                assert (req["build"],req["watermark"],req["team"],req["tenant"],req["previous"])==(build,version,team,tenant,previous)
                for role,key in registered.items():
                    Ed25519PublicKey.from_public_bytes(key).verify(bytes.fromhex(envelope[role]),rfc8785.dumps(req))
                binding,sha=images[ident]
                assert binding["version"]==version and binding["output"]==json.loads(manifest)["outputs"][version+"/A"]
                assert sha==binding["output"]["sha256"]==verified["outputs"][version+"/A"]["sha256"]
            assert list(db.execute("SELECT tenant,team,id FROM active"))==[(tenant,"A",active)]
            journal={(t,k,s):(r,img,h) for t,k,s,r,img,h in db.execute("SELECT * FROM sent_subscription")}
        physical=receipts(snapshot/"batch.sqlite")|receipts(snapshot/"control.sqlite")
        expected={(tenant,k,1) for k in [*keys,"control"]}
        if i>=1: expected.add((tenant,"control",2))
        if i>=2: expected.update((tenant,k,2) for k in keys)
        assert set(physical)==set(journal)==expected
        assert all(physical[k]==v for k,v in prior.items())
        for k,(recipient,version,image,sha,delivered_at) in physical.items():
            assert version=="v"+str(k[2]) and journal[k]==(recipient,image,sha) and images[image][1]==sha
        times=[]
        outcomes=Counter()
        for r in [r for r in rows if r["phase"]==phase]:
            assert end["started_at"]<=r["started"]<=r["finished"]<=end["ended_at"] and r["elapsed_ns"]>0
            assert (r["watermark"],r["image"])==(phase[:2],active)
            key=r["subscription"]
            seq=int(phase[1]); physical_key=(tenant,key,seq)
            if key not in grants:
                assert r["response"]=={"denied":"No active report subscription"} and physical_key not in physical
                action="denied"
            else:
                assert r["response"]==dict(tenant=tenant,subscription=key,release_seq=seq,image=active,sha256=physical[physical_key][3])
                action="existing" if physical_key in prior else "new"
            outcomes[action]+=1
            if key!="control":
                times.append(r["elapsed_ns"]/1e6)
        summary[phase]=dict(calls=len(times)+1,outcomes=dict(outcomes),publisher_receipts=len(journal),
                            batch_receipts=sum(v[0]=="batch" for v in physical.values()),control_receipts=sum(v[0]=="control" for v in physical.values()),
                            batch_end_to_end_p95_ms=round(sorted(times)[ceil(0.95*len(times))-1],4))
        prior=physical
    assert prior==receipts(folder/"batch.sqlite")|receipts(folder/"control.sqlite")
    assert len({v[3] for v in prior.values()})==2
    return immutable(base/"review/subscription-withdrawal.json",dict(candidate=end["candidate"],program=ref(Path(__file__).resolve()),
        registration=end["registration"],execution=ref(ends[0]),phases=summary,ordinary_api_calls=len(rows),independent_inboxes=2,
        withdrawn_distinct_subscriptions=len(keys),withdrawn_new_deliveries=0,prior_batch_workbooks_preserved=100,
        restored_new_deliveries=100,repeated_new_deliveries=0,control_versions_preserved=2,physical_total=len(prior),
        scope="Ordinary local subscription delivery. Read grants remained current. Full API latency includes plan and workbook readback. Denials are observed at the caller and reconciled against both durable journals; these records do not demonstrate a separate product-side denial audit or a hosted publishing channel."))


if __name__=="__main__":
    print(verify())
