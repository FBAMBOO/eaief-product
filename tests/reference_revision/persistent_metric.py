"""Verify withdrawal at the final product read using a real isolated source-authority change."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
REV = ROOT/"evidence/reference-revision/20261130"


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    package = REV/"reference-product-008/EAIEF-REF.zip"
    with TemporaryDirectory(prefix="pgm8-") as temp:
        home = Path(temp).resolve()
        with ZipFile(package) as z:
            for name,pin in json.loads(z.read("inventory.json")).items():
                f = (home/"app"/name).resolve()
                raw = z.read(name)
                assert f.is_relative_to(home/"app") and sha256(raw).hexdigest()==pin
                f.parent.mkdir(exist_ok=True,parents=True)
                f.write_bytes(raw)
        sys.path.insert(0,str(home/"app/integrations/20261130/analysis-workspace"))
        import workspace as w
        a=w.analysis
        a.INPUTS=ROOT/".runtime/verified"
        source=REV/"admission/paired-pilot-008/run-002/site_east-facts.sqlite"
        months=["2028-02","2028-03"]
        profile=w.period_binding(source,months,29)
        pin=a.snapshot(source)
        definition=dict(profile=profile,watermark=pin)
        live=dict(profile,watermark=pin)
        with a.metric_catalog(home/"catalog",live,expected=live) as (auth,admin,observer):
            before=w.query_periods(source,definition,months,29,authorization=auth)
            assert before["state"]=="ok"
            calls=[]
            class Observed:
                session=auth.session
                def evaluate(self,*args,**kwargs):
                    if len(calls)==2:
                        admin.execute("UPDATE eaief_catalog.source_evidence SET authorized=false WHERE tenant='site_east' AND entity_id='metric-catalog'")
                    result=auth.evaluate(*args,**kwargs)
                    calls.append(dict(status=result["status"],roots=result["roots"]))
                    return result
            try:
                w.query_periods(source,definition,months,29,authorization=Observed())
            except PermissionError as exc:
                denial=str(exc)
            else:
                raise AssertionError("Delivered after native source withdrawal")
            assert len(calls)==3 and not calls[-1]["roots"] and "before delivery" in denial
            active=observer.execute("SELECT authorized FROM eaief_catalog.source_evidence WHERE tenant='site_east' AND entity_id='metric-catalog'").fetchone()[0]
            assert active is False and a.snapshot(source)==pin
            result=dict(candidate=sha256(package.read_bytes()).hexdigest(),source_watermark=pin,normal=before,checks=calls,
                        denied=denial,native_authorized=active,tenant=auth.session,role="G-level regression with live disposable authorities")
            (out/"observations.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf8")


if __name__=="__main__":
    run(Path(sys.argv[1]).resolve())
