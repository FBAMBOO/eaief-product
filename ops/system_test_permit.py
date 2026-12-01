"""Read the active CR-F2-005 registration for staged legacy acceptance fixtures."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path


def start(node):
    path = Path(os.environ["EAIEF_TEST_REGISTRATION"])
    root = Path(os.environ["EAIEF_TEST_REPOSITORY"])
    def opened(link):
        raw = (root/link["path"]).read_bytes()
        if sha256(raw).hexdigest()!=link["sha256"]:
            raise ValueError("Changed registered evidence")
        return json.loads(raw)
    raw = path.read_bytes()
    plan = json.loads(raw)
    ledger = opened(json.loads((root/"evidence/system-revision/005/dispatch/current.json").read_bytes())["ledger"])
    prior = opened(plan["ledger"])
    current_time = datetime.now(timezone.utc)
    if not (plan["revision"]==ledger["revision"]=="CR-F2-005" and
            plan["candidate"]==ledger["reference_candidate"]==prior["reference_candidate"] and
            datetime.fromisoformat(plan["registered_at"])<=current_time<datetime.fromisoformat(plan["until"])):
        raise ValueError("Invalid current candidate or test window")
    scope = "S-SCOPE-"+node
    if node not in plan["nodes"] or ledger["nodes"][node]["waiting_on"] or ledger["nodes"][scope]["state"]!="AUTO_ADMITTED" or ledger["nodes"][scope]["receipt"]!=plan["scopes"][node]:
        raise ValueError("Card is outside the active isolated test scope")
    return dict(node=node,candidate=plan["candidate"],scope=plan["scopes"][node],
                registration_sha256=sha256(raw).hexdigest(),at=current_time.isoformat())


def finish(node, opening):
    closing = start(node)
    if {k:v for k,v in closing.items() if k!="at"}!={k:v for k,v in opening.items() if k!="at"}:
        raise ValueError("Test scope changed during the run")
    return closing
