"""Retain the original relation panel and add strict authority reconciliation controls."""
import json
from pathlib import Path
import sys

from relations import RelationIndex
from trial import ROOT, main, sha


def trial(plan,out):
    node="X-SCOPE-W04-T03"
    if main(node,plan,out):
        raise AssertionError("original relation panel")
    records=[]
    def check(name,expected,actual):
        records.append(dict(case=name,actual=actual,expected=expected,passed=actual==expected))
    for profile in ("none","partial","mature"):
        for label,alteration in (("text-false",{"reconciled":"false"}),("text-true",{"reconciled":"true"}),
                                 ("number",{"reconciled":1}),("unknown",{"reconciled":None}),
                                 ("different-root",{"root":"foreign-root"}),("unverified",{"verified":False}),
                                 ("withdrawn-scope",{"allowed":False})):
            idx=RelationIndex("a",profile,lambda tenant,source: None)
            raw=dict(tenant="a",source_id="source-1",entity="counter",name="usage",unit="kg",grain="item",
                     root="root-1",allowed=True,verified=True,value=5,revision=1)
            idx.accept(raw);idx.accept(dict(raw,revision=None))
            idx.accept(raw|{"revision":3,"reconciled":True}|alteration)
            check(profile+"/"+label+"/unknown","no_evidence",idx.resolve("u1","usage","kg","item")["status"])
            idx.accept(raw|{"revision":4})
            check(profile+"/"+label+"/no-implicit-release","no_evidence",idx.resolve("u2","usage","kg","item")["status"])
            idx.accept(raw|{"revision":4,"reconciled":True})
            check(profile+"/"+label+"/equal-watermark","no_evidence",idx.resolve("u3","usage","kg","item")["status"])
            idx.accept(raw|{"revision":5,"reconciled":True})
            check(profile+"/"+label+"/renewed-source","candidate",idx.resolve("u4","usage","kg","item")["status"])
    def save(file,obj):
        file.write_text(json.dumps(obj,indent=2,ensure_ascii=False),encoding="utf8")
    subject=json.loads((out/"subject.json").read_bytes());source=Path(__file__).resolve()
    subject["files"][source.relative_to(ROOT).as_posix()]=sha(source.read_bytes())
    save(out/"subject.json",subject)
    save(out/"reconciliation.json",records)
    manifest=json.loads((out/"manifest.json").read_bytes());manifest["checks"]+=len(records)
    manifest["failures"].extend(r["case"] for r in records if not r["passed"])
    manifest["artifact_sha256"].update({n:sha((out/n).read_bytes()) for n in ("subject.json","reconciliation.json")})
    save(out/"manifest.json",manifest)
    print(manifest["checks"],manifest["failures"],sha((out/"subject.json").read_bytes()))
    return bool(manifest["failures"])


if __name__=="__main__":
    raise SystemExit(trial(*(Path(x) for x in sys.argv[1:])))
