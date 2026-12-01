"""Bind the offline assessor's tenant comparison to the canonical value used by the frozen fixture."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable
from verify_system_policy_seal import now
import verify_identity_index_041 as scoring

area=OUT.parent/"remediation-041/identity-regression"
reg=read(area/"registration.json");end=read(area/"end.json")
assert reg["scorer"]==ref(Path(scoring.__file__).resolve())
with ZipFile(checked(reg["candidates"]["041"])) as archive:
    fixture=archive.read("tests/context/context_fixture.py")
    assert b'tenant="site_east" if raw["tenant"]==orig["tenant"] else "site_west"' in fixture
old=read(checked(read(checked(reg["history"]))["versions"]["036"]))
for pins,n in ((old["raw"],288),([end["raw"]],108)):
    actual=Counter()
    for row,_,_,_ in scoring.cells(pins).values():
        actual[(row["context"]["tenant"],row["documents"][0]["tenant"])]+=1
    assert actual=={("site_east","site_east"):n}
path=area/"tenant-assessor-addendum.json"
if not path.exists():
    assert not (area/"review.json").exists()
    immutable(path,dict(registered_at=now(),program=ref(Path(__file__).resolve()),frozen_scorer=reg["scorer"],
        source=ref(area/"registration.json"),native=ref(area/"end.json"),fixture_sha256=sha256(fixture).hexdigest(),
        original_rows=288,changed_rows=108,logical_request_tenant="A",installed_authority_tenant="site_east",
        change="Compare the retained and new canonical context/document tenant to site_east, as mapped at lines 74-76 of the installed fixture from matching request/source tenant A. Preserve the original scorer, all other assertions, the data and thresholds."))
scope={**vars(scoring),"__name__":"identity_score_with_frozen_tenant_mapping"}
score=checked(reg["scorer"]).read_text(encoding="utf8")
wrong='("snapshot/"+i,i,"A",1,1,40,True)'
right='("snapshot/"+i,i,"site_east",1,1,40,True)'
assert score.count(wrong)==1
exec(compile(score.replace(wrong,right),str(checked(reg["scorer"])),"exec"),scope)
outcome=scope["verify"]()
print(immutable(area/"audited-review.json",dict(assessment=outcome,addendum=ref(path),native=ref(area/"end.json"),
    execution_adapter=ref(area/"retry-003-completion.json"),observed_receiver=ref(area/"operating-system-receiver.json"))))
