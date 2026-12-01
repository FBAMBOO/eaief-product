"""Run the registered CASE-01 product flow on the admitted installed reference."""
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir

sys.path.insert(0, str(Path(__file__).resolve().parent))
import system_dispatch as d
from reference_dispatch import atomic, decode, encoded, read, ref, require
sys.path.insert(0, str(d.ROOT / "tests/reference_revision/f4"))
import candidate_env


def run():
    ledger_ref = decode((d.QUEUE/"current.json").read_bytes())["ledger"]
    ledger = read(ledger_ref)
    node = "W12-T05"
    require(ledger["nodes"][node]["state"] in ("READY","PARTIAL_EVIDENCE","MEASURED_FAILURE"), "Task not admitted")
    candidate = ledger["reference_candidate"]
    cards = ref(d.BASE/"tasks/session_cards.json")
    card = next(c for c in read(cards)["tasks"] if c["id"] == node)
    spec = card["case_spec"]
    base = d.RUN/"cases"/node
    base.mkdir(parents=True,exist_ok=True)
    with d.case_writer(base):
        out = base/("attempt-%03d" % (1+len(list(base.glob("attempt-*")))))
        out.mkdir()
    clock = datetime.now(timezone.utc)
    fixtures = d.ROOT/".runtime/verified/F11/input_v1/pilot"
    interpreter = Path(gettempdir()).resolve()/"e3q11a/service/python.exe"
    registration = dict(revision=d.REVISION, node=node, candidate=candidate, ledger=ledger_ref, cards=cards,
                        product_entry="integrations/20261130/analysis-cases/run.py", runner=ref(Path(__file__).resolve()),
                        staging=ref(Path(candidate_env.__file__)), data_origin="SYNTHETIC",
                        fixture={f.name:ref(f) for f in sorted(fixtures.iterdir()) if f.is_file()},
                        steps=spec["steps"], branches=spec["negative_branches"], standard=card["acceptance"],
                        registered_at=clock.isoformat(), until=(clock+timedelta(minutes=30)).isoformat())
    atomic(out/"registration.json", encoded(registration))
    end = dict(registration=ref(out/"registration.json"),started_at=d.stamp())
    try:
        candidate_env.CANDIDATE = d.ROOT/candidate["path"]
        with TemporaryDirectory(prefix="eaief-case01-",ignore_cleanup_errors=True) as temp:
            home = Path(temp).resolve()
            candidate_env.stage(home,"trial")
            result = subprocess.run([interpreter,"-I","-B","-X","utf8",home/registration["product_entry"],"CASE-01",out/"raw"],
                                    cwd=home,env=dict(os.environ,TEMP=str(interpreter.parents[2]),TMP=str(interpreter.parents[2])),
                                    capture_output=True,timeout=1200)
            atomic(out/"output.log",result.stdout+result.stderr)
            end.update(exit_code=result.returncode,log=ref(out/"output.log"))
            require(result.returncode==0,"Product runner failed. See "+str(out/"output.log"))
        observations = decode((out/"raw/observations.json").read_bytes())
        require([r["step"] for r in observations]==[s["run_id"] for s in spec["steps"]],"Incomplete CASE-01 trace")
        end.update(outcome="OBSERVED",raw={p.name:ref(p) for p in sorted((out/"raw").iterdir())})
    except BaseException as exc:
        end.update(outcome="ERROR",error=str(exc))
        raise
    finally:
        atomic(out/"end.json",encoded(dict(**end,ended_at=d.stamp())))
    print(out)


if __name__=="__main__":
    run()
