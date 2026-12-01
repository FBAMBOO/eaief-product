"""Issue the 41 registered historical choices and their withdrawals on a clean 036 install."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import run_framed_choice_033 as native
from verify_system_reuse import checked,read,ref

AREA=native.trial.BASE/'remediation-036/historical-admission'
ZIP=native.trial.BASE/'release-036/candidate/EAIEF-REF.zip'
PRIOR=native.trial.BASE/'remediation-034/historical-admission'
SELF=Path(__file__).resolve()


def register():
    AREA.mkdir(parents=True,exist_ok=True);oldseal=ref(PRIOR/'end.json')
    prev=read(checked(read(checked(oldseal))['registration']))
    material=read(checked(prev['public']));assert len(material)==41
    impact=ref(ZIP.parent.parent/'impact.json');assert read(checked(impact))['candidate']==ref(ZIP)
    native.freeze(AREA/'public.json',material);p=AREA/'registration.json'
    assert (AREA/'public.json').read_bytes()==checked(prev['public']).read_bytes()
    return native.freeze(p,dict(registered_at=read(p)['registered_at'] if p.exists() else native.trial.stamp(),
        candidate=ref(ZIP),parent=oldseal,public=ref(AREA/'public.json'),impact=impact,driver=ref(SELF),
        worker=ref(Path(native.__file__).resolve()),scope='Repeat the 39 historical admission keys and two registered development controls unchanged on 036. Preserve all 41 receipts for initial and post-withdrawal calls, actual native token IDs and echo. Compare every 034 admission, true overflow, choice, and route; do not assume reproducibility of changed bytes.'))


if __name__=='__main__':
    native.DEST,native.ZIP,native.SELF,native.register=AREA,ZIP,SELF,register
    if sys.argv[1:2]==['worker']:native.worker(Path(sys.argv[2]).resolve())
    else:print(native.run())
