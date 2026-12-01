"""Read the synthetic business evidence and a separate model draft for one exact benchmark key."""
import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

ROOT=Path(__file__).resolve().parents[3]
DEFAULT=ROOT/"evidence/isolated-development/20261130/analysis/matrix-business-001"


def inspect(path,task,variant,seed,round_name):
    report=json.loads((path/"manifest.json").read_bytes())
    registration=path/"registration.json"
    database=path/"bindings.sqlite"
    if (sha256(registration.read_bytes()).hexdigest()!=report["registration"] or
            sha256(database.read_bytes()).hexdigest()!=report["database"]):
        raise ValueError("Business evidence differs from its registered manifest")
    bindings=json.loads(registration.read_bytes())
    if round_name not in bindings["rounds"] or task not in bindings["tasks"]:
        raise ValueError("No business observation registered for this task and round")
    with closing(sqlite3.connect(database.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        row=db.execute("SELECT authority,drafts,cli_stdout FROM bindings WHERE task=? AND variant=? AND seed=?",
                       (task,variant,seed)).fetchone()
    if row is None:
        raise ValueError("No business observation registered for this exact variant and seed")
    authority,drafts=json.loads(row[0]),json.loads(row[1])
    authority.pop("queries_match_draft")
    draft=drafts[round_name]
    if draft["automatic_business_authority"] is not False:
        raise ValueError("Unexpected use of a draft as business authority")
    return dict(key=dict(task=task,variant=variant,seed=seed),round=round_name,
                business_observation=authority,cli_stdout_sha256=sha256(row[2]).hexdigest(),
                model_draft=dict(text=draft["text"],state=draft["draft_disposition"],stop=draft["stop"],
                                 response_sha256=draft["response_sha256"]),classification="synthetic engineering",
                formal_score=None)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--evidence",type=Path,default=DEFAULT)
    cli.add_argument("--task",required=True)
    cli.add_argument("--variant",required=True)
    cli.add_argument("--seed",required=True,type=int)
    cli.add_argument("--round",choices=["matrix","matrix-concise"],default="matrix-concise")
    args=cli.parse_args()
    try:
        result=inspect(args.evidence,args.task,args.variant,args.seed,args.round)
    except (ValueError,OSError,sqlite3.Error) as exc:
        cli.exit(2,str(exc)+"\n")
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
