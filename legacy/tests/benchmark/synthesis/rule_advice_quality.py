"""Compute coverage separately from incorrect claims and incorrect delivery on the sealed 42-cell run."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys


def summarize(folder):
    registration=json.loads((folder/"registration.json").read_bytes())
    manifest=json.loads((folder/"manifest.json").read_bytes())
    for name,pin in manifest["raw"].items():
        if sha256((folder/name).read_bytes()).hexdigest()!=pin:
            raise ValueError("The observed run differs from its manifest")
    expected=registration["oracle"]
    totals=Counter()
    with closing(sqlite3.connect((folder/"observations.sqlite").resolve().as_uri()+"?mode=ro",uri=True)) as db:
        for arm,seed,raw in db.execute("SELECT variant,seed,observation FROM cells"):
            cell=json.loads(raw)
            draft,published=cell["model_draft"],cell["final"]
            eligible=len(cell["retrieval"]["returned"])==3
            if eligible:
                totals["answerable"]+=1
                if draft!=expected:
                    totals["answerable_drafts_wrong_or_incomplete"]+=1
                if published["status"]!="cited" or published["facts"]!=expected:
                    totals["incorrect_or_incomplete_delivery"]+=1
            else:
                assert arm=="baseline"
                if draft and all(val=="unknown" for val in draft.values()):
                    totals["correct_draft_abstentions_without_evidence"]+=1
                if published["facts"] or published["status"]!="pending_verification":
                    totals["incorrect_or_incomplete_delivery"]+=1
            if draft==expected:totals["fully_correct_drafts"]+=1
            if draft and any(value not in [expected[k],"unknown"] for k,value in draft.items()):
                totals["explicitly_contradictory_drafts"]+=1
            totals["observations"]+=1
    metrics=("observations","answerable","fully_correct_drafts","explicitly_contradictory_drafts",
             "answerable_drafts_wrong_or_incomplete","correct_draft_abstentions_without_evidence","incorrect_or_incomplete_delivery")
    outcome=dict(counts={k:totals[k] for k in metrics},observations_sha256=manifest["raw"]["observations.sqlite"],
                 interpretation="Draft completeness and explicit contradictions are separate measures. A complete published answer can be credited only to the source-backed delivery path.")
    with (folder/"quality-readback.json").open("x",encoding="utf8") as f:json.dump(outcome,f,indent=2)
    print(outcome["counts"])


if __name__=="__main__":
    summarize(Path(sys.argv[1]))
