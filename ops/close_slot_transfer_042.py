"""Seal a single handoff after all admitted 042 transfer receivers have closed."""
from contextlib import closing
from datetime import datetime,timezone
import sqlite3
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/'remediation-042'


def close():
    release=BASE/'transfer-receiver-release.json';gate=ref(BASE/'transfer/admission.json');admission=read(checked(gate));eligibility=admission['eligible']
    assert type(eligibility) is bool and read(checked(admission['independent_development']))['eligible_for_fresh_blind']==eligibility
    mandatory=ref(BASE/'post-generation-transfer/native/end.json');m=read(checked(mandatory));assert read(checked(m['registration']))['sample_size']==576
    def rows(pins,want):
        total=0
        for p in pins:
            with closing(sqlite3.connect(checked(p).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:total+=db.execute('select count(*) from cells').fetchone()[0]
        assert total==want
        return total
    decisions=rows(m['raw'],576);runs={}
    if eligibility:
        for v in ('036','042'):
            p=ref(BASE/f'transfer/blind-native-{v}/end.json');e=read(checked(p));assert read(checked(e['registration']))['admission']==gate
            n=rows(read(checked(e['versions'][v]))['raw'],288);runs[v]=dict(end=p,native_rows=n);decisions+=n
    else:
        panel=BASE/'transfer/panel';assert ref(panel/'commitment.json')==admission['commitment']
        assert not (panel/'opened.json').exists() and not (BASE/'transfer/blind-native-036/end.json').exists() and not (BASE/'transfer/blind-native-042/end.json').exists()
    return immutable(release,dict(registered_at=read(release)['registered_at'] if release.exists() else datetime.now(timezone.utc).isoformat(),
        program=ref(Path(__file__).resolve()),mandatory_native_end=mandatory,conditional_admission=gate,eligible_for_retrieval_blind=eligibility,
        retrieval_native_ends=runs,total_native_rows=decisions,conditional_state='all_admitted_runs_closed' if eligibility else 'independent_screen_failed_oracle_stays_locked',
        scope='All admitted 042 transfer model subprocesses exited before their end receipts. The next owner must still check the live process list. Offline scoring can proceed separately.'))


if __name__=='__main__':print(close())
