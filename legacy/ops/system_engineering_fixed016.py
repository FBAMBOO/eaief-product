"""Run the identical registered engineering routing on the fixed-budget same-build panel."""
from hashlib import sha256
from pathlib import Path

root=Path(__file__).resolve().parents[1]
prior=root/"ops/system_engineering_cells.py"
archive=root/"evidence/system-revision/005/engineering/run-002/driver.py"
assert prior.read_bytes()==archive.read_bytes()
assert sha256(archive.read_bytes()).hexdigest()=="f9070030eea6ac91f34204e17df28a3a117ee428462cf37cb7feeed1c85be145"
source=prior.read_text("utf8")
changes={
    'PANEL = BASE / "evaluation/decision-matrix"':'PANEL = BASE / "evaluation/decision-matrix-fixed-016-r2"',
    'PANEL/"fixed-answers.json"':'ROOT / read(PANEL/"protocol.json")["preexisting_key"]["path"]',
    'execution_candidate=ref(PACKAGE),model_candidate=serial["candidate"]':'candidate=ref(PACKAGE),execution_candidate=ref(PACKAGE),model_candidate=serial["candidate"],original_driver=ref(ROOT/"evidence/system-revision/005/engineering/run-002/driver.py")',
    'run(BASE/"engineering"/sys.argv[1])':'run(BASE/"engineering"/"same-016"/sys.argv[1])'}
for old,new in changes.items():
    assert old in source
    source=source.replace(old,new)
exec(compile(source,str(prior),"exec"),dict(__file__=__file__,__name__="__main__"))
