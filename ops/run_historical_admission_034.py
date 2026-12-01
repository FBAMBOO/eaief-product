"""Reissue all historical admission and withdrawal requests against the actual formal 034 package."""
from hashlib import sha256
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import run_framed_choice_033 as native

PILOT=native.trial.BASE/"remediation-033/dictionary-literal-development"
AREA=native.trial.BASE/"remediation-034/historical-admission"
FORMAL=native.trial.BASE/"release-034/candidate/EAIEF-REF.zip"
SELF=Path(__file__).resolve()


def register():
    area=AREA;area.mkdir(parents=True,exist_ok=True)
    pilot=native.read(PILOT/"qualification.json")
    assert pilot["eligible_for_independent_holdout"] and pilot["native_keys"]==41
    previous=native.read(PILOT/"native/registration.json")
    assert previous["candidate"]==pilot["candidate"]
    impact=native.read(FORMAL.parent.parent/"impact.json")
    assert impact["candidate"]==native.trial.pin(FORMAL)
    product_sources={}
    runtime="tests/context/native_model.py"
    with ZipFile(FORMAL) as build,ZipFile(native.trial.ROOT/pilot["candidate"]["path"]) as old:
        for member in ("src/eaief/context/choices.py","src/eaief/context/framed_choice.py",runtime):
            official=sha256(build.read(member)).hexdigest();earlier=sha256(old.read(member)).hexdigest()
            product_sources[member]=dict(official=official,pilot=earlier,equal=official==earlier)
    template=PILOT/"native/public.json";assert native.trial.pin(template)==previous["public"]
    native.freeze(area/"public.json",native.read(template))
    reg=area/"registration.json"
    native.freeze(reg,dict(registered_at=native.read(reg)["registered_at"] if reg.exists() else native.trial.stamp(),
        candidate=native.trial.pin(FORMAL),build_impact=native.trial.pin(FORMAL.parent.parent/"impact.json"),
        pilot_qualification=native.trial.pin(PILOT/"qualification.json"),pilot_candidate=pilot["candidate"],
        pilot_registration=native.trial.pin(PILOT/"native/registration.json"),matched_members=product_sources,
        public=native.trial.pin(area/"public.json"),driver=native.trial.pin(SELF),worker=native.trial.pin(Path(native.__file__)),
        scope="Fresh formal-034 installation, model and receipt window. Repeat exactly the 39 historical admission keys plus two development controls, with original grants and one withdrawal check each. Material and protocol match the earlier qualification; the new run must produce its own receipts."))


if __name__=="__main__":
    native.DEST,native.ZIP,native.SELF,native.register=AREA,FORMAL,SELF,register
    if sys.argv[1:2]==["worker"]:native.worker(Path(sys.argv[2]))
    else:print(native.run())
