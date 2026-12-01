"""Replay the frozen score with its standard-library sqlite3 dependency bound."""
from datetime import datetime,timezone
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_line_index_041 as grader
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def run(stage):
    assert stage in ('original','blind'); plan=read(grader.BASE/'native/protocol.json')
    assert checked(plan['reviewer'])==Path(grader.__file__).resolve()
    p=grader.BASE/'native/score-import-binding.json'
    if not p.exists():assert not (grader.PANEL/'opened.json').exists()
    record=immutable(p,dict(registered_at=read(p)['registered_at'] if p.exists() else datetime.now(timezone.utc).isoformat(),
        program=ref(Path(__file__).resolve()),scorer=plan['reviewer'],prior_anchors=plan['old_native'],
        change='The frozen score reached receipts() then raised NameError on sqlite3.connect; bind the missing Python standard library sqlite3 module. No scores, code paths, business keys, native receipts or thresholds are changed.'))
    grader.sqlite3=sqlite3
    result=grader.original() if stage=='original' else grader.blind()
    return immutable(grader.BASE/stage/'replay-receipt.json',dict(binding=record,result=result))


if __name__=='__main__':print(run(sys.argv[1]))
