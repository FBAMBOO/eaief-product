"""Cross two directional distractors using the unchanged 036 product and prior double-on receipts."""
from contextlib import closing
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_identity_transfer_040 as previous
from verify_system_reuse import checked, read, ref
from verify_system_root_causes_025 import immutable

BASE = previous.BASE.parent / "identity-factor"
STATES = ("prototype_only", "foreign_final_only", "neither")
SELF = Path(__file__).resolve()
engine = previous.engine


def without_direction(text, kind):
    lines = text.splitlines()
    indexes = [i for i, line in enumerate(lines) if line.startswith(kind + " {")]
    [i] = indexes
    changed, n = re.subn(r'("finding":")[^"]+("[,}])', r'\g<1>unspecified\2', lines[i])
    assert n == 1 and len(changed) <= len(lines[i])
    lines[i] = changed.ljust(len(lines[i]))
    result = "\n".join(lines)
    assert len(result) == len(text)
    return result


def register():
    origin = read(checked(ref(previous.RUN / "registration.json")))
    all_questions = read(checked(origin["public"]))
    cases = [q for q in all_questions if "Register note: another pair was reviewed." in q["record"].splitlines()]
    assert len(cases) == 6
    publics = {}
    for state in STATES:
        rows = []
        for q in cases:
            text = q["record"]
            if state != "prototype_only":
                text = without_direction(text, "Working suggestion")
            if state != "foreign_final_only":
                text = without_direction(text, "Final pair finding")
            rows.append(dict(q, record=text))
        publics[state] = immutable(BASE / state / "public.json", rows)
    plan = BASE / "protocol.json"
    return immutable(plan, dict(registered_at=read(plan)["registered_at"] if plan.exists() else engine.now(),
        program=ref(SELF), reviewer=ref(SELF.with_name("verify_identity_factor_040.py")), prior=ref(previous.RUN / "end.json"),
        original_review=ref(previous.BASE / "review/identity-case-review.json"), ancestor=ref(previous.SELF),
        registration=ref(previous.RUN / "registration.json"), candidate=origin["candidates"]["036"],
        descriptor=origin["descriptor"], weights=origin["weights"], worker=origin["worker"], public=publics,
        predecessor_path="evidence/system-revision/005/remediation-040/serialized-source/development/end.json",
        criterion="Six native wrong-pair cases, unchanged original question, identifiers, row order, resolutions, request caps and six-family set. One 2x2 cross of the working suggestion for the requested pair and final finding for a different pair. For a disabled source change only its directional finding to unspecified and pad the line to exactly its original character length; preserve all identifiers and document shape. No record supplies a final finding on the requested pair. Both-enabled is the sealed original 36 receipts. Three other cells use 108 fresh 036/7B physical full-arm decisions: all three rotations and both original budgets. Report complete aligned per-key four-cell tables, counts matching the original directional distractor, unknown, and other. For each source report gains/losses when introduced alone above the both-neutral control and alongside the other source. A wrong answer already present under both-neutral does not establish a causal flip. This paired mechanism diagnostic confers no qualification credit."))


def family(reg, state, home):
    folder = BASE / state
    out = folder / "036"
    out.mkdir(exist_ok=True)
    plan = read(checked(reg)); original = read(checked(plan["registration"])); public = checked(plan["public"][state])
    docs = {q["id"]: q["record"] for q in read(public)}
    source = folder / "records.sqlite"
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY,body TEXT NOT NULL)")
        if not db.execute("SELECT 1 FROM records LIMIT 1").fetchone():
            db.executemany("INSERT INTO records VALUES(?,?)", docs.items())
        assert dict(db.execute("SELECT id,body FROM records")) == docs
    file = folder / "registration.json"
    registration = immutable(file, dict(registered_at=read(file)["registered_at"] if file.exists() else engine.now(),
        protocol=reg, candidates=original["candidates"], weights=plan["weights"], public=plan["public"][state],
        source=ref(source), runner=ref(SELF), worker=plan["worker"], descriptor=plan["descriptor"]))
    start = out / "start.json"
    immutable(start, dict(registration=registration, started=read(start)["started"] if start.exists() else engine.now()))
    end = folder / "end.json"
    if end.exists():
        return ref(end)
    shutil.copyfile(public, home / "public.json"); shutil.copyfile(source, home / "records.sqlite")
    for lane in range(3):
        with (out / f"lane-{lane}.log").open("ab") as log:
            subprocess.run([engine.SERVICE,"-I","-B","-X","utf8",SELF,"worker",state,home,str(lane)],
                           cwd=engine.TEMP, stdout=log, stderr=log, check=True)
    raw = sorted(out.glob("lane-*.sqlite")); assert len(raw) == 3
    for f in raw:
        with closing(sqlite3.connect(f.as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
            assert db.execute("SELECT count(*) FROM cells").fetchone() == (12,)
    p = out / "end.json"
    receipt = immutable(p, dict(registration=registration, candidate=plan["candidate"], started=read(start)["started"],
        ended=read(p)["ended"] if p.exists() else engine.now(), raw=[ref(f) for f in raw]))
    return immutable(end, dict(registration=registration, versions={"036":receipt}, sealed_at=engine.now()))


def run():
    plan = register(); p = read(checked(plan))
    from verify_system_reuse import ROOT
    handoff = ref(ROOT / p["predecessor_path"])
    if (BASE / "end.json").exists():
        return ref(BASE / "end.json")
    with TemporaryDirectory(prefix="eaief-id-factor-040-", ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve(); engine.candidate_env.CANDIDATE=checked(p["candidate"]); engine.candidate_env.stage(home,"trial")
        receipts={state:family(plan,state,home) for state in STATES}
    return immutable(BASE / "end.json", dict(protocol=plan, predecessor=handoff, studies=receipts, finished=engine.now()))


if __name__ == "__main__":
    if sys.argv[1:2] == ["worker"]:
        import run_order_transfer_040 as underlying
        state, folder, lane = sys.argv[2:]; assert state in STATES
        underlying.PANEL, underlying.RUN, underlying.SELF = previous.PANEL, BASE / state, SELF
        # Preserve the original sealed worker. Only the D_full arm needs new inputs.
        underlying.engine.ARMS = ["D_full"]
        underlying.worker(Path(folder).resolve(), int(lane))
    else:
        print(register() if sys.argv[1:] == ["register"] else run())
